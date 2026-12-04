from __future__ import annotations

import logging
import math
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import requests
from tenacity import (
    RetryCallState,
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

from .config import Settings
from .payload import parse_source_ts
from .query import SearchQuery
from .windows import Window

log = logging.getLogger(__name__)

_TRANSIENT_ERRORS = (
    requests.ConnectionError,
    requests.Timeout,
    requests.exceptions.ChunkedEncodingError,
    requests.exceptions.ContentDecodingError,
)


class AdzunaError(Exception):
    pass


class RetryableError(AdzunaError):
    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class NonRetryableError(AdzunaError):
    pass


@dataclass
class Page:
    total: int
    items: list[dict[str, Any]] = field(default_factory=list)
    invalid: int = 0

    @property
    def oldest_created(self) -> datetime | None:
        dates = [d for d in (parse_source_ts(i.get("created")) for i in self.items) if d]
        return min(dates) if dates else None


@dataclass
class ScanStats:
    pages: int = 0
    total: int | None = None
    stop_reason: str = ""

    @property
    def window_covered(self) -> bool:
        return self.stop_reason in {"window_covered", "end_of_results"}


def parse_page(body: Any) -> Page:
    if not isinstance(body, dict):
        raise RetryableError(f"Неожиданный тип ответа: {type(body).__name__}")
    if "exception" in body:
        raise RetryableError(f"API вернул ошибку: {body.get('display') or body.get('exception')}")
    results = body.get("results")
    if not isinstance(results, list):
        raise RetryableError("В ответе нет массива results")
    try:
        total = int(body.get("count") or 0)
    except (TypeError, ValueError):
        total = 0

    page = Page(total=total)
    for item in results:
        if isinstance(item, dict) and item.get("id") not in (None, ""):
            page.items.append(item)
        else:
            page.invalid += 1
    return page


def _parse_retry_after(response: requests.Response) -> float | None:
    value = response.headers.get("Retry-After")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        return None  # HTTP-date не поддерживается: пауза по экспоненте


def _error_detail(response: requests.Response) -> str:
    try:
        body = response.json()
        if isinstance(body, dict):
            return str(body.get("display") or body.get("exception") or body)[:300]
    except ValueError:
        pass
    return response.text[:300]


class _WaitRetryAfterOrExponential:
    def __init__(self, initial: float, maximum: float) -> None:
        self._maximum = maximum
        self._exponential = wait_exponential_jitter(initial=initial, max=maximum, jitter=initial)

    def __call__(self, retry_state: RetryCallState) -> float:
        exc = retry_state.outcome.exception() if retry_state.outcome else None
        if isinstance(exc, RetryableError) and exc.retry_after is not None:
            return min(exc.retry_after, self._maximum)
        return self._exponential(retry_state)


def _log_before_sleep(retry_state: RetryCallState) -> None:
    exc = retry_state.outcome.exception() if retry_state.outcome else None
    sleep = retry_state.next_action.sleep if retry_state.next_action else 0
    log.warning(
        "Попытка %s не удалась: %s — повтор через %.1f с", retry_state.attempt_number, exc, sleep
    )


class AdzunaClient:
    def __init__(
        self,
        settings: Settings,
        session: requests.Session | None = None,
        *,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        if not settings.app_id or not settings.app_key:
            raise NonRetryableError(
                "Не заданы ADZUNA_APP_ID / ADZUNA_APP_KEY "
                "(бесплатный ключ: https://developer.adzuna.com/signup)"
            )
        self.settings = settings
        self.session = session or requests.Session()
        self.session.headers.update(
            {"User-Agent": settings.user_agent, "Accept": "application/json"}
        )
        self._sleep = sleep
        self._clock = clock
        self._now = now
        self._last_request_at: float | None = None
        self._retrying = Retrying(
            stop=stop_after_attempt(settings.http_max_attempts),
            wait=_WaitRetryAfterOrExponential(
                settings.http_backoff_initial_seconds, settings.http_backoff_max_seconds
            ),
            retry=retry_if_exception_type(RetryableError),
            sleep=sleep,
            before_sleep=_log_before_sleep,
            reraise=True,
        )
        self.requests_made = 0

    def _redact(self, text: str) -> str:
        for secret in (self.settings.app_key, self.settings.app_id):
            if secret:
                text = text.replace(secret, "***")
        return text

    def _throttle(self) -> None:
        interval = self.settings.request_min_interval_seconds
        if interval <= 0:
            return
        now = self._clock()
        if self._last_request_at is not None:
            wait = interval - (now - self._last_request_at)
            if wait > 0:
                self._sleep(wait)
        self._last_request_at = self._clock()

    def _request(self, url: str, params: dict[str, Any]) -> Page:
        self._throttle()
        self.requests_made += 1
        try:
            response = self.session.get(
                url, params=params, timeout=self.settings.http_timeout_seconds
            )
        except _TRANSIENT_ERRORS as exc:
            # from None: в исходном исключении URL с ключом
            raise RetryableError(
                self._redact(f"Сетевая ошибка: {exc.__class__.__name__}: {exc}")
            ) from None
        except requests.RequestException as exc:
            raise NonRetryableError(
                self._redact(f"Ошибка запроса: {exc.__class__.__name__}: {exc}")
            ) from None

        code = response.status_code
        if code == 429 or code >= 500:
            raise RetryableError(
                self._redact(f"HTTP {code}: {_error_detail(response)}"),
                retry_after=_parse_retry_after(response),
            )
        if code in (401, 403):
            raise NonRetryableError(f"HTTP {code}: неверные ADZUNA_APP_ID / ADZUNA_APP_KEY")
        if code >= 400:
            raise NonRetryableError(self._redact(f"HTTP {code}: {_error_detail(response)}"))
        try:
            body = response.json()
        except ValueError as exc:
            raise RetryableError(f"Невалидный JSON: {exc}") from None
        return parse_page(body)

    def fetch_page(
        self, country: str, page: int, max_days_old: int, query: SearchQuery | None = None
    ) -> Page:
        s = self.settings
        params: dict[str, Any] = {
            "app_id": s.app_id,
            "app_key": s.app_key,
            "results_per_page": s.results_per_page,
            "sort_by": "date",
            "max_days_old": max_days_old,
            "content-type": "application/json",
        }
        if query is not None:
            params.update(query.api_params())
        else:
            if s.what:
                params["what"] = s.what
            if s.category:
                params["category"] = s.category
        url = f"{s.base_url.rstrip('/')}/jobs/{country}/search/{page}"
        return self._retrying(self._request, url, params)

    def iter_pages(
        self, window: Window, country: str, scan: ScanStats, query: SearchQuery | None = None
    ) -> Iterator[Page]:
        """Страницы от новых к старым, пока не покрыто начало окна.

        Вакансии свежее конца окна тоже возвращаются: вставка идемпотентна.
        """
        s = self.settings
        days_needed = math.ceil((self._now() - window.start).total_seconds() / 86400) + 1
        max_days_old = max(1, min(days_needed, s.max_days_old_cap))
        if days_needed > s.max_days_old_cap:
            log.warning(
                "Начало окна %s глубже max_days_old_cap=%s дн. — окно покрыто частично",
                window,
                s.max_days_old_cap,
            )

        max_pages = (query.max_pages if query else None) or s.max_pages_per_country
        for page_no in range(1, max_pages + 1):
            if self.requests_made >= s.max_requests_per_run:
                scan.stop_reason = "request_budget"
                log.warning(
                    "%s: исчерпан бюджет запросов (%s) на прогон", country, s.max_requests_per_run
                )
                return
            page = self.fetch_page(country, page_no, max_days_old, query)
            scan.pages += 1
            if scan.total is None:
                scan.total = page.total
            if page.items:
                yield page

            oldest = page.oldest_created
            if oldest is not None and oldest < window.start:
                scan.stop_reason = "window_covered"
                break
            if len(page.items) + page.invalid < s.results_per_page:
                scan.stop_reason = "end_of_results"
                break
        else:
            scan.stop_reason = "page_cap"
            log.warning("%s: достигнут лимит страниц (%s)", country, max_pages)

        if days_needed > s.max_days_old_cap and scan.window_covered:
            scan.stop_reason = "age_cap"
