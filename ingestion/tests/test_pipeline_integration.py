from dataclasses import replace
from datetime import timedelta

import psycopg2
import pytest
from conftest import NOW, make_job

from vacancy_ingest.adzuna import AdzunaClient, RetryableError
from vacancy_ingest.db import RawStore
from vacancy_ingest.pipeline import run_ingestion
from vacancy_ingest.windows import Window

pytestmark = pytest.mark.integration
WINDOW = Window(NOW - timedelta(days=1), NOW)


@pytest.fixture
def store(dsn):
    with RawStore(dsn) as s:
        s.ensure_schema()
        with s.connect() as conn, conn.cursor() as cur:
            cur.execute(
                "truncate raw.search_hits, raw.adzuna_job_versions, raw.load_runs restart identity"
            )
        yield s


def _count(dsn, sql="select count(*) from raw.adzuna_job_versions"):
    with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(sql)
        return cur.fetchone()[0]


def _run(settings, store):
    client = AdzunaClient(settings, sleep=lambda _: None, now=lambda: NOW)
    return run_ingestion(settings, WINDOW, store=store, client=client)


def _jobs(count, minutes=10):
    return [make_job(i, NOW - timedelta(minutes=minutes * i)) for i in range(count)]


def test_rerun_is_idempotent(settings, fake_api, store, dsn):
    fake_api.jobs["gb"] = _jobs(25)

    first = _run(settings, store)
    second = _run(settings, store)

    assert first.inserted == 25 and first.unique_fetched == 25 and first.in_window == 25
    assert second.inserted == 0 and second.skipped == 25
    assert _count(dsn) == 25
    assert _count(dsn, "select count(*) from raw.load_runs where status = 'success'") == 2


def test_several_countries_are_loaded(settings, fake_api, store, dsn):
    fake_api.jobs = {"gb": _jobs(5), "de": _jobs(3)}
    stats = _run(replace(settings, countries=("gb", "de")), store)
    assert stats.inserted == 8
    assert _count(dsn, "select count(distinct country_code) from raw.adzuna_job_versions") == 2


def test_changed_vacancy_creates_new_version(settings, fake_api, store, dsn):
    fake_api.jobs["gb"] = [make_job(1, NOW), make_job(2, NOW)]
    _run(settings, store)

    fake_api.jobs["gb"][0] = make_job(1, NOW, salary_min=99_999)
    stats = _run(settings, store)

    assert stats.inserted == 1
    assert _count(dsn) == 3
    assert _count(dsn, "select count(distinct job_id) from raw.adzuna_job_versions") == 2


def test_service_keys_are_not_stored(settings, fake_api, store, dsn):
    fake_api.jobs["gb"] = [make_job(1, NOW)]
    _run(settings, store)
    assert (
        _count(
            dsn,
            "select count(*) from raw.adzuna_job_versions where payload::text like '%__CLASS__%'",
        )
        == 0
    )


def test_truncated_scan_is_recorded(settings, fake_api, store, dsn):
    fake_api.jobs["gb"] = _jobs(100, minutes=1)
    stats = _run(replace(settings, max_pages_per_country=2), store)
    assert stats.truncated and stats.inserted == 20
    assert _count(dsn, "select count(*) from raw.load_runs where truncated") == 1


def test_failure_mid_load_then_retry_completes_without_duplicates(settings, fake_api, store, dsn):
    fake_api.jobs["gb"] = _jobs(25)
    # стр. 1 успешна, дальше API «лежит» дольше, чем длятся HTTP-ретраи → задача падает
    fake_api.fail_after_calls = 1
    with pytest.raises(RetryableError):
        _run(settings, store)
    fake_api.fail_after_calls = None

    assert _count(dsn) == 10  # первая страница уже закоммичена
    assert _count(dsn, "select count(*) from raw.load_runs where status = 'failed'") == 1

    retry = _run(settings, store)  # «ретрай Airflow»
    assert retry.inserted == 15 and retry.skipped == 10
    assert _count(dsn) == 25


def test_new_tracking_token_does_not_create_version(settings, fake_api, store, dsn):
    fake_api.jobs["gb"] = [make_job(1, NOW, adref="first")]
    _run(settings, store)
    fake_api.jobs["gb"] = [make_job(1, NOW, adref="second")]
    stats = _run(settings, store)
    assert stats.inserted == 0
    assert (
        _count(
            dsn, "select count(*) from raw.adzuna_job_versions where payload->>'adref' = 'first'"
        )
        == 1
    )
