from __future__ import annotations

import os
from dataclasses import dataclass, field

from . import __version__

# Коды стран из пути /jobs/{country}/search
SUPPORTED_COUNTRIES = frozenset(
    {
        "at",
        "au",
        "be",
        "br",
        "ca",
        "ch",
        "de",
        "es",
        "fr",
        "gb",
        "in",
        "it",
        "mx",
        "nl",
        "nz",
        "pl",
        "sg",
        "us",
        "za",
    }
)


def _env_str(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value.strip() if value and value.strip() else default


def _env_opt_str(name: str, default: str | None = None) -> str | None:
    if name not in os.environ:
        return default
    return os.environ[name].strip() or None  # пустое значение отключает фильтр


def _env_int(name: str, default: int) -> int:
    value = os.environ.get(name, "").strip()
    return int(value) if value else default


def _env_float(name: str, default: float) -> float:
    value = os.environ.get(name, "").strip()
    return float(value) if value else default


def _env_list(name: str, default: str = "", *, lower: bool = False) -> tuple[str, ...]:
    raw = os.environ.get(name, default)
    items = (item.strip() for item in raw.split(","))
    return tuple(item.lower() if lower else item for item in items if item)


@dataclass(frozen=True)
class Settings:
    base_url: str = "https://api.adzuna.com/v1/api"
    app_id: str = ""
    app_key: str = field(default="", repr=False)
    # Страны и фильтры для разовых загрузок из CLI; DAG берёт их из поисковых заданий
    countries: tuple[str, ...] = ("gb", "de")
    what: str | None = "data"
    category: str | None = "it-jobs"
    results_per_page: int = 50  # максимум API

    max_pages_per_country: int = 20
    max_requests_per_run: int = 80  # включая HTTP-ретраи
    max_days_old_cap: int = 30

    default_lookback_hours: int = 24  # окно `vacancy-ingest load` без --start/--end

    http_timeout_seconds: float = 30.0
    http_max_attempts: int = 5
    http_backoff_initial_seconds: float = 2.0
    http_backoff_max_seconds: float = 60.0
    request_min_interval_seconds: float = 3.0
    user_agent: str = f"vacancy-pipeline/{__version__}"

    # Служебные ключи: вырезаются из JSON и хэша
    drop_keys: tuple[str, ...] = ("__CLASS__",)
    # Трекинговые ключи: хранятся, но не входят в хэш версии
    volatile_keys: tuple[str, ...] = ("adref",)

    def __post_init__(self) -> None:
        if not self.countries:
            raise ValueError("Не задана ни одна страна (ADZUNA_COUNTRIES)")
        unsupported = sorted(set(self.countries) - SUPPORTED_COUNTRIES)
        if unsupported:
            raise ValueError(
                f"Страны {unsupported} не поддерживаются. "
                f"Допустимые коды: {', '.join(sorted(SUPPORTED_COUNTRIES))}"
            )
        if not 1 <= self.results_per_page <= 50:
            raise ValueError("results_per_page должен быть от 1 до 50")

    @classmethod
    def from_env(cls) -> Settings:
        d = cls()
        return cls(
            base_url=_env_str("ADZUNA_BASE_URL", d.base_url).rstrip("/"),
            app_id=_env_str("ADZUNA_APP_ID", ""),
            app_key=_env_str("ADZUNA_APP_KEY", ""),
            countries=_env_list("ADZUNA_COUNTRIES", ",".join(d.countries), lower=True),
            what=_env_opt_str("ADZUNA_WHAT", d.what),
            category=_env_opt_str("ADZUNA_CATEGORY", d.category),
            results_per_page=_env_int("ADZUNA_RESULTS_PER_PAGE", d.results_per_page),
            max_pages_per_country=_env_int("ADZUNA_MAX_PAGES_PER_COUNTRY", d.max_pages_per_country),
            max_requests_per_run=_env_int("ADZUNA_MAX_REQUESTS_PER_RUN", d.max_requests_per_run),
            max_days_old_cap=_env_int("ADZUNA_MAX_DAYS_OLD_CAP", d.max_days_old_cap),
            default_lookback_hours=_env_int(
                "INGEST_DEFAULT_LOOKBACK_HOURS", d.default_lookback_hours
            ),
            http_timeout_seconds=_env_float("HTTP_TIMEOUT_SECONDS", d.http_timeout_seconds),
            http_max_attempts=_env_int("HTTP_MAX_ATTEMPTS", d.http_max_attempts),
            http_backoff_initial_seconds=_env_float(
                "HTTP_BACKOFF_INITIAL_SECONDS", d.http_backoff_initial_seconds
            ),
            http_backoff_max_seconds=_env_float(
                "HTTP_BACKOFF_MAX_SECONDS", d.http_backoff_max_seconds
            ),
            request_min_interval_seconds=_env_float(
                "HTTP_MIN_INTERVAL_SECONDS", d.request_min_interval_seconds
            ),
            user_agent=_env_str("HTTP_USER_AGENT", d.user_agent),
            drop_keys=_env_list("INGEST_DROP_KEYS", ",".join(d.drop_keys)) or d.drop_keys,
            volatile_keys=_env_list("INGEST_VOLATILE_KEYS", ",".join(d.volatile_keys)),
        )
