from dataclasses import replace
from datetime import datetime, timedelta, timezone
from functools import partial

import psycopg2
import pytest
from conftest import CONTROL_DDL, NOW, make_job

from vacancy_ingest import pipeline
from vacancy_ingest.adzuna import AdzunaClient, RetryableError
from vacancy_ingest.db import RawStore
from vacancy_ingest.runner import finalize, plan_tick, run_job

pytestmark = pytest.mark.integration


@pytest.fixture
def control(admin_dsn, dsn):
    with psycopg2.connect(admin_dsn) as conn, conn.cursor() as cur:
        cur.execute(CONTROL_DDL)
        cur.execute(
            "truncate control.search_profiles, control.run_requests, control.pipeline_settings "
            "restart identity"
        )
        cur.execute("insert into control.pipeline_settings values (1, true, 240, 80, 7, 60, now())")
        cur.execute(
            """
            insert into control.search_profiles
                (name, enabled, country, what, interval_hours, max_pages)
            values ('DE UK', true, 'gb', 'data', 1, 5), ('Выкл', false, 'gb', 'bi', 1, 5)
            """
        )
    with RawStore(dsn) as store:
        store.ensure_schema()
        with store.connect() as conn, conn.cursor() as cur:
            cur.execute(
                "truncate raw.search_hits, raw.adzuna_job_versions, raw.load_runs restart identity"
            )
    return admin_dsn


@pytest.fixture
def clock_at_now(monkeypatch):
    # глубину окна клиент считает от текущего времени, а тесты живут в фиксированном NOW
    monkeypatch.setattr(pipeline, "AdzunaClient", partial(AdzunaClient, now=lambda: NOW))


def _sql(dsn, sql, params=None):
    with psycopg2.connect(dsn) as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall() if cur.description else cur.rowcount


def _settings(settings):
    return replace(settings, countries=("gb",))


def test_full_tick_loads_profile_links_hits_and_finalizes_request(
    settings, fake_api, control, dsn, clock_at_now
):
    fake_api.jobs["gb"] = [make_job(i, NOW - timedelta(hours=i)) for i in range(12)]
    (req_id,) = _sql(
        control,
        "insert into control.run_requests (kind, scope, profile_id, status, requested_at) "
        "values ('scrape', 'profile', 2, 'triggered', now()) returning id",
    )[0]

    plan = plan_tick(_settings(settings), dsn, now=NOW, dag_run_id="run-1", own_request_id=req_id)
    # задание 1 — по расписанию (новое), 2 — выключено, но запущено заявкой оператора
    assert sorted((j["profile_id"], j["reason"]) for j in plan["jobs"]) == [
        (1, "schedule"),
        (2, "request"),
    ]
    assert plan["claimed_requests"] == [{"id": req_id, "kind": "scrape"}]
    assert _sql(control, "select status from control.run_requests")[0][0] == "running"

    for job in plan["jobs"]:
        stats = run_job(_settings(settings), dsn, job, dag_run_id="run-1")
        assert stats["search_profile_id"] == job["profile_id"]

    # фильтры задания ушли в API
    assert {c.get("what") for c in fake_api.calls} == {"data", "bi"}
    hits = _sql(
        dsn, "select search_profile_id, count(*) from raw.search_hits group by 1 order by 1"
    )
    assert hits == [(1, 12), (2, 12)]
    assert (
        _sql(dsn, "select count(*) from raw.adzuna_job_versions")[0][0] == 12
    )  # вакансии — один раз

    result = finalize(dsn, plan, dag_run_id="run-1", dbt_ok=True)
    assert result["ok"] and result["failed_profiles"] == []
    status, message = _sql(control, "select status, message from control.run_requests")[0]
    assert status == "success"
    # заявка оператора идёт первой — она и загрузила вакансии
    assert message == "«Выкл»: найдено вакансий 12, новых версий 12; скоринг пересчитан"


def test_next_tick_respects_interval_and_moves_window(
    settings, fake_api, control, dsn, clock_at_now
):
    fake_api.jobs["gb"] = [make_job(i, NOW - timedelta(hours=i)) for i in range(3)]
    first = plan_tick(_settings(settings), dsn, now=NOW, dag_run_id="r1")
    run_job(_settings(settings), dsn, first["jobs"][0], dag_run_id="r1")

    again = plan_tick(_settings(settings), dsn, now=NOW + timedelta(minutes=15), dag_run_id="r2")
    assert again["jobs"] == [] and not again["run_dbt"]

    later = plan_tick(_settings(settings), dsn, now=NOW + timedelta(hours=1), dag_run_id="r3")
    (job,) = later["jobs"]
    # окно — от конца прошлого минус нахлёст 60 мин
    assert job["window_start"] == (NOW - timedelta(minutes=60)).isoformat()


def test_failed_profile_fails_request_and_watermark_stays(settings, fake_api, control, dsn):
    fake_api.fail_after_calls = 0  # API лежит
    (req_id,) = _sql(
        control,
        "insert into control.run_requests (kind, scope, profile_id, status) "
        "values ('scrape', 'profile', 1, 'triggered') returning id",
    )[0]
    plan = plan_tick(_settings(settings), dsn, now=NOW, dag_run_id="r1", own_request_id=req_id)
    with pytest.raises(RetryableError):
        run_job(_settings(settings), dsn, plan["jobs"][0], dag_run_id="r1")

    result = finalize(dsn, plan, dag_run_id="r1", dbt_ok=True)
    assert not result["ok"] and result["failed_profiles"] == [1]
    status, message = _sql(control, "select status, message from control.run_requests")[0]
    assert status == "failed" and message.startswith(
        "не загрузились: DE UK (RetryableError: HTTP 503"
    )

    # сразу после падения задание не дёргаем (пауза), через 2 часа — снова в плане,
    # и окно по-прежнему «с начала»: водяной знак не сдвинулся
    real_now = datetime.now(timezone.utc).replace(microsecond=0)
    soon = plan_tick(_settings(settings), dsn, now=real_now, dag_run_id="r2")
    assert soon["jobs"] == []
    later = real_now + timedelta(hours=2)
    retry = plan_tick(_settings(settings), dsn, now=later, dag_run_id="r3")
    assert retry["jobs"][0]["window_start"] == (later - timedelta(days=7)).isoformat()


def test_outbox_request_is_claimed_once(settings, control, dsn):
    # Airflow был недоступен: заявка осталась queued — её забирает тик расписания
    _sql(
        control,
        "insert into control.run_requests (kind, scope, status, requested_at) "
        "values ('rescore', 'all', 'queued', now() - interval '5 minutes')",
    )
    _sql(
        control,
        "update control.search_profiles set enabled = false",
    )
    first = plan_tick(_settings(settings), dsn, now=NOW, dag_run_id="tick-1")
    second = plan_tick(_settings(settings), dsn, now=NOW, dag_run_id="tick-2")
    assert first["claimed_requests"] == [{"id": 1, "kind": "rescore"}] and first["run_dbt"]
    assert second["claimed_requests"] == [] and not second["run_dbt"]


def test_daily_budget_counts_previous_runs(settings, fake_api, control, dsn):
    _sql(control, "update control.pipeline_settings set daily_request_budget = 3")
    fake_api.jobs["gb"] = [make_job(i, NOW - timedelta(hours=i)) for i in range(40)]
    plan = plan_tick(_settings(settings), dsn, now=NOW, dag_run_id="r1")
    stats = run_job(_settings(settings), dsn, plan["jobs"][0], dag_run_id="r1")
    assert stats["requests"] == 3 and stats["truncated"]

    # бюджет на 24 часа исчерпан: следующий тик ничего не запускает
    after = plan_tick(_settings(settings), dsn, now=NOW + timedelta(hours=1), dag_run_id="r2")
    assert after["jobs"] == []
    assert after["skipped"] == [
        {"profile_id": 1, "reason": "daily_budget_exhausted", "run_request_ids": []}
    ]


def test_housekeeping_marks_zombie_loads_and_requests_failed(settings, control, dsn):
    with RawStore(dsn) as store, store.connect() as conn, conn.cursor() as cur:
        cur.execute(
            "insert into raw.load_runs (source, window_start, window_end, started_at) "
            "values ('adzuna', now() - interval '1 day', now(), now() - interval '7 hours')"
        )
    _sql(
        control,
        "insert into control.run_requests (kind, scope, status, started_at) "
        "values ('rescore', 'all', 'running', now() - interval '7 hours')",
    )
    plan_tick(_settings(settings), dsn, now=NOW, dag_run_id="r1")
    assert _sql(dsn, "select status from raw.load_runs where load_id = 1")[0][0] == "failed"
    status, message = _sql(control, "select status, message from control.run_requests")[0]
    assert status == "failed"
    assert message == "прогон прерван: нет итогового статуса за 6 ч"


def test_request_for_all_profiles_reports_budget_skips(settings, fake_api, control, dsn):
    _sql(control, "update control.search_profiles set enabled = true")
    _sql(control, "update control.pipeline_settings set daily_request_budget = 1")
    fake_api.jobs["gb"] = [make_job(i, NOW - timedelta(hours=i)) for i in range(3)]
    (req_id,) = _sql(
        control,
        "insert into control.run_requests (kind, scope, status) "
        "values ('scrape', 'all', 'triggered') returning id",
    )[0]
    plan = plan_tick(_settings(settings), dsn, now=NOW, dag_run_id="r1", own_request_id=req_id)
    assert [j["profile_id"] for j in plan["jobs"]] == [1]  # лимита — на одно задание
    run_job(_settings(settings), dsn, plan["jobs"][0], dag_run_id="r1")

    finalize(dsn, plan, dag_run_id="r1", dbt_ok=True)
    status, message = _sql(control, "select status, message from control.run_requests")[0]
    assert status == "failed"
    assert "пропущены из-за дневного лимита API задания #2" in message
    assert "«DE UK»: найдено вакансий 3" in message
