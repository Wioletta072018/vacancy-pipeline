from datetime import datetime, timedelta, timezone

from vacancy_ingest.planner import (
    PipelineConfig,
    Profile,
    ProfileState,
    RunRequest,
    build_plan,
    is_due,
)

NOW = datetime(2026, 12, 2, 11, 0, tzinfo=timezone.utc)
CONFIG = PipelineConfig(daily_request_budget=240, max_requests_per_run=80)


def profile(pid=1, **kw):
    defaults = dict(id=pid, name=f"p{pid}", country="gb", what="data", interval_hours=1)
    return Profile(**{**defaults, **kw})


def plan(profiles, states=None, requests=(), used=0, config=CONFIG, now=NOW):
    return build_plan(
        now=now,
        config=config,
        profiles=list(profiles),
        states=states or {},
        requests=list(requests),
        requests_used_24h=used,
        max_days_old_cap=30,
    )


def test_new_profile_is_due_with_initial_lookback():
    result = plan([profile()])
    assert len(result.jobs) == 1
    job = result.jobs[0]
    assert job.reason == "schedule"
    assert job.window_start == (NOW - timedelta(days=CONFIG.initial_lookback_days)).isoformat()
    assert job.window_end == NOW.isoformat()
    assert job.query["country"] == "gb" and job.query["what"] == "data"
    assert result.run_dbt


def test_not_due_before_interval_but_due_within_tolerance():
    p = profile(interval_hours=6)
    assert not is_due(p, ProfileState(last_success_end=NOW - timedelta(hours=5)), NOW)
    # тик в 11:00 не должен пропустить задание, окно которого закончилось в 05:02
    assert is_due(p, ProfileState(last_success_end=NOW - timedelta(hours=5, minutes=58)), NOW)


def test_failure_cooldown_prevents_hammering_api():
    p = profile(interval_hours=24)
    recent = ProfileState(
        last_success_end=NOW - timedelta(days=2), last_failure_at=NOW - timedelta(minutes=20)
    )
    old = ProfileState(
        last_success_end=NOW - timedelta(days=2), last_failure_at=NOW - timedelta(minutes=70)
    )
    assert not is_due(p, recent, NOW)
    assert is_due(p, old, NOW)


def test_window_starts_at_watermark_and_catches_up_after_outage():
    # последняя полная загрузка — сутки назад (дальше всё падало): окно добирает пропуск
    state = ProfileState(
        last_success_end=NOW - timedelta(days=1), last_complete_end=NOW - timedelta(days=1)
    )
    job = plan([profile()], {1: state}).jobs[0]
    expected = NOW - timedelta(days=1) - timedelta(minutes=CONFIG.overlap_minutes)
    assert job.window_start == expected.isoformat()


def test_truncated_run_does_not_move_watermark():
    state = ProfileState(
        last_success_end=NOW - timedelta(hours=2),  # частичная загрузка
        last_complete_end=NOW - timedelta(hours=10),
    )
    job = plan([profile()], {1: state}).jobs[0]
    assert job.window_start == (NOW - timedelta(hours=11)).isoformat()


def test_window_is_capped_by_max_days_old():
    state = ProfileState(
        last_success_end=NOW - timedelta(days=90), last_complete_end=NOW - timedelta(days=90)
    )
    job = plan([profile()], {1: state}).jobs[0]
    assert job.window_start == (NOW - timedelta(days=30)).isoformat()


def test_disabled_scheduler_and_profiles_run_only_on_request():
    off = PipelineConfig(scheduler_enabled=False)
    assert plan([profile()], config=off).jobs == []
    assert plan([profile(enabled=False)]).jobs == []

    result = plan(
        [profile(enabled=False)],
        requests=[RunRequest(id=7, kind="scrape", profile_id=1, lookback_hours=48)],
        config=off,
    )
    assert [j.reason for j in result.jobs] == ["request"]
    assert result.jobs[0].run_request_ids == [7]
    assert result.jobs[0].window_start == (NOW - timedelta(hours=48)).isoformat()


def test_request_for_deleted_profile_fails():
    result = plan(
        [profile()],
        {1: ProfileState(last_success_end=NOW)},
        [RunRequest(id=3, kind="scrape", profile_id=99)],
    )
    assert result.failed_requests == {3: "поисковое задание удалено"}
    assert result.jobs == []


def test_rescore_request_runs_dbt_without_scraping():
    result = plan(
        [profile()],
        {1: ProfileState(last_success_end=NOW)},
        [RunRequest(id=4, kind="rescore", scope="all")],
    )
    assert result.jobs == [] and result.run_dbt


def test_scope_all_runs_every_enabled_profile():
    profiles = [profile(1), profile(2), profile(3, enabled=False)]
    states = {i: ProfileState(last_success_end=NOW) for i in (1, 2, 3)}
    result = plan(profiles, states, [RunRequest(id=5, kind="scrape", scope="all")])
    assert sorted(j.profile_id for j in result.jobs) == [1, 2]
    assert all(j.run_request_ids == [5] for j in result.jobs)


def test_nothing_due_means_no_dbt():
    result = plan([profile()], {1: ProfileState(last_success_end=NOW - timedelta(minutes=10))})
    assert result.jobs == [] and not result.run_dbt


def test_daily_budget_exhausted_skips_and_fails_requests():
    result = plan(
        [profile(1), profile(2)],
        requests=[RunRequest(id=9, kind="scrape", profile_id=2)],
        used=240,
    )
    assert result.jobs == []
    assert {s["reason"] for s in result.skipped} == {"daily_budget_exhausted"}
    assert 9 in result.failed_requests


def test_budget_is_shared_and_requests_go_first():
    profiles = [profile(1), profile(2), profile(3)]
    states = {
        1: ProfileState(last_success_end=NOW - timedelta(hours=5)),
        2: ProfileState(last_success_end=NOW - timedelta(hours=9)),
        3: ProfileState(last_success_end=NOW - timedelta(minutes=5)),
    }
    result = plan(profiles, states, [RunRequest(id=1, kind="scrape", profile_id=3)], used=238)
    # осталось 2 запроса: заявка оператора, затем самое «старое» задание
    assert [j.profile_id for j in result.jobs] == [3, 2]
    assert all(j.max_requests == 1 for j in result.jobs)
    assert result.skipped == [
        {"profile_id": 1, "reason": "daily_budget_exhausted", "run_request_ids": []}
    ]


def test_partially_runnable_request_is_not_failed_upfront():
    """Заявка «все задания», когда лимита хватает не на все: не проваливается в плане,
    пропущенные задания перечислит finalize."""
    profiles = [profile(1), profile(2), profile(3)]
    states = {i: ProfileState(last_success_end=NOW) for i in (1, 2, 3)}
    result = plan(profiles, states, [RunRequest(id=8, kind="scrape", scope="all")], used=238)
    assert [j.profile_id for j in result.jobs] == [1, 2]
    assert result.failed_requests == {}
    assert result.skipped == [
        {"profile_id": 3, "reason": "daily_budget_exhausted", "run_request_ids": [8]}
    ]


def test_share_is_capped_by_max_requests_per_run():
    result = plan([profile(1), profile(2)])
    assert [j.max_requests for j in result.jobs] == [80, 80]
