import logging
from dataclasses import replace
from datetime import timedelta

import pytest
import requests
from conftest import NOW, SECRET_KEY, make_job

from vacancy_ingest.adzuna import (
    AdzunaClient,
    NonRetryableError,
    RetryableError,
    ScanStats,
    _WaitRetryAfterOrExponential,
    parse_page,
)
from vacancy_ingest.windows import Window

WINDOW = Window(NOW - timedelta(days=1), NOW)


def _client(settings, sleeps=None):
    sleeps = [] if sleeps is None else sleeps
    return AdzunaClient(settings, sleep=sleeps.append, now=lambda: NOW)


def _scan(client, window=WINDOW, country="gb"):
    scan = ScanStats()
    items = [job for page in client.iter_pages(window, country, scan) for job in page.items]
    return items, scan


def _jobs_every(minutes: int, count: int, start=NOW):
    return [make_job(i, start - timedelta(minutes=minutes * i)) for i in range(count)]


def test_parse_page_counts_invalid_items():
    page = parse_page({"count": 3, "results": [make_job(1, NOW), {"title": "без id"}, "мусор"]})
    assert page.total == 3 and len(page.items) == 1 and page.invalid == 2


def test_parse_page_exception_in_body_is_retryable():
    with pytest.raises(RetryableError, match="Service busy"):
        parse_page({"exception": "SERVICE_BUSY", "display": "Service busy"})
    with pytest.raises(RetryableError, match="results"):
        parse_page({"count": 0})


def test_missing_credentials_fail_fast(settings):
    with pytest.raises(NonRetryableError, match="ADZUNA_APP_ID"):
        AdzunaClient(replace(settings, app_key=""))


def test_pages_until_end_of_results(settings, fake_api):
    fake_api.jobs["gb"] = _jobs_every(minutes=5, count=25)  # все внутри окна
    items, scan = _scan(_client(settings))
    assert len(items) == 25
    assert [c["page"] for c in fake_api.calls] == [1, 2, 3]
    assert scan.stop_reason == "end_of_results" and scan.window_covered


def test_stops_once_page_reaches_window_start(settings, fake_api):
    # 100 вакансий раз в час: в суточное окно попадают первые ~24
    fake_api.jobs["gb"] = _jobs_every(minutes=60, count=100)
    items, scan = _scan(_client(settings))
    assert scan.stop_reason == "window_covered"
    assert len(fake_api.calls) == 3  # 30 вакансий ≥ 25 ч, дальше не листаем
    assert all(c["sort_by"] == "date" for c in fake_api.calls)


def test_max_days_old_follows_window_start(settings, fake_api):
    window = Window(NOW - timedelta(days=2, hours=1), NOW)
    _scan(_client(settings), window)
    assert fake_api.calls[0]["max_days_old"] == "4"  # ceil(2.04) + 1


def test_page_cap_marks_scan_truncated(settings, fake_api):
    fake_api.jobs["gb"] = _jobs_every(minutes=1, count=200)
    _, scan = _scan(_client(replace(settings, max_pages_per_country=2)))
    assert scan.stop_reason == "page_cap" and not scan.window_covered


def test_request_budget_stops_scan(settings, fake_api):
    fake_api.jobs["gb"] = _jobs_every(minutes=1, count=200)
    client = _client(replace(settings, max_requests_per_run=3))
    _, scan = _scan(client)
    assert scan.stop_reason == "request_budget"
    assert client.requests_made == 3


def test_age_cap_marks_scan_truncated(settings, fake_api):
    window = Window(NOW - timedelta(days=40), NOW)
    _, scan = _scan(_client(replace(settings, max_days_old_cap=30)), window)
    assert fake_api.calls[0]["max_days_old"] == "30"
    assert scan.stop_reason == "age_cap" and not scan.window_covered


def test_filters_are_sent(settings, fake_api):
    _scan(_client(replace(settings, what="data engineer", category="it-jobs")))
    assert fake_api.calls[0]["what"] == "data engineer"
    assert fake_api.calls[0]["category"] == "it-jobs"


def test_retries_on_5xx_then_succeeds(settings, fake_api):
    fake_api.jobs["gb"] = [make_job(1, NOW)]
    fake_api.failures = [(503, None, {}), (502, None, {})]
    items, _ = _scan(_client(settings))
    assert len(items) == 1 and len(fake_api.calls) == 3


def test_429_respects_retry_after(settings, fake_api):
    s = replace(settings, http_backoff_max_seconds=120)
    fake_api.jobs["gb"] = [make_job(1, NOW)]
    fake_api.failures = [(429, {"Retry-After": "7"}, {"exception": "RATE_LIMIT"})]
    sleeps: list[float] = []
    _scan(_client(s, sleeps))
    assert sleeps == [7.0]


def test_gives_up_after_max_attempts(settings, fake_api):
    fake_api.failures = [(503, None, {})] * 10
    with pytest.raises(RetryableError):
        _scan(_client(settings))
    assert len(fake_api.calls) == settings.http_max_attempts


def test_auth_error_is_not_retried(settings, fake_api):
    fake_api.failures = [(401, None, {"exception": "AUTH_FAIL"})]
    with pytest.raises(NonRetryableError, match="ADZUNA_APP_KEY"):
        _scan(_client(settings))
    assert len(fake_api.calls) == 1


def test_bad_request_is_not_retried(settings, fake_api):
    fake_api.failures = [(400, None, {"exception": "INVALID_CATEGORY", "display": "Bad category"})]
    with pytest.raises(NonRetryableError, match="Bad category"):
        _scan(_client(settings))


def test_network_error_is_retried_and_key_is_redacted(settings, monkeypatch, caplog):
    client = _client(settings)
    calls = {"n": 0}

    def flaky_get(url, params=None, **kwargs):
        calls["n"] += 1
        raise requests.ConnectionError(
            f"HTTPSConnectionPool: Max retries exceeded with url: {url}?app_key={params['app_key']}"
        )

    monkeypatch.setattr(client.session, "get", flaky_get)
    with caplog.at_level(logging.WARNING), pytest.raises(RetryableError) as err:
        client.fetch_page("gb", 1, max_days_old=2)
    assert calls["n"] == settings.http_max_attempts
    assert SECRET_KEY not in str(err.value) and "***" in str(err.value)
    assert err.value.__cause__ is None  # исходное исключение с URL не прикрепляется
    assert SECRET_KEY not in caplog.text


def test_broken_body_is_retried(settings, monkeypatch):
    client = _client(settings)
    calls = {"n": 0}

    def broken_get(url, params=None, **kwargs):
        calls["n"] += 1
        raise requests.exceptions.ChunkedEncodingError("Connection broken: IncompleteRead")

    monkeypatch.setattr(client.session, "get", broken_get)
    with pytest.raises(RetryableError):
        client.fetch_page("gb", 1, max_days_old=2)
    assert calls["n"] == settings.http_max_attempts


def test_other_request_errors_fail_fast_and_are_redacted(settings, monkeypatch):
    client = _client(settings)

    def bad_get(url, params=None, **kwargs):
        raise requests.exceptions.InvalidURL(f"bad url {url}?app_key={params['app_key']}")

    monkeypatch.setattr(client.session, "get", bad_get)
    with pytest.raises(NonRetryableError) as err:
        client.fetch_page("gb", 1, max_days_old=2)
    assert SECRET_KEY not in str(err.value)
    assert err.value.__cause__ is None


def test_exponential_wait_is_capped():
    wait = _WaitRetryAfterOrExponential(initial=2, maximum=10)

    class State:
        attempt_number = 10
        outcome = None

    assert wait(State()) <= 10


def test_throttle_spaces_requests(settings, fake_api):
    s = replace(settings, request_min_interval_seconds=2.5)
    fake_api.jobs["gb"] = _jobs_every(minutes=5, count=25)
    sleeps: list[float] = []
    clock = iter([0.0, 0.0, 0.5, 0.5, 1.0, 1.0]).__next__
    client = AdzunaClient(s, sleep=sleeps.append, clock=clock, now=lambda: NOW)
    _scan(client)
    assert sleeps == pytest.approx([2.0, 2.0])
