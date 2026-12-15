from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

from .config import Settings
from .control import ControlStore
from .db import RawStore
from .pipeline import run_ingestion
from .planner import RunRequest, build_plan
from .query import SearchQuery
from .windows import Window, parse_ts

log = logging.getLogger(__name__)


def plan_tick(
    settings: Settings,
    dsn: str,
    *,
    now: datetime,
    dag_run_id: str,
    own_request_id: int | None = None,
    claim: bool = True,
    extra_requests: list[RunRequest] | None = None,
) -> dict[str, Any]:
    """План тика. С claim=True забирает заявки из админки и прибирает зависшие записи."""
    now = now.astimezone(timezone.utc).replace(microsecond=0)
    with RawStore(dsn, application_name=f"plan:{dag_run_id}"[:60]) as store:
        store.ensure_schema()
        control = ControlStore(store)
        if claim:
            control.housekeeping()
        config = control.load_config()
        profiles = control.load_profiles()
        states = control.load_states()
        claimed = control.claim_requests(dag_run_id, own_request_id) if claim else []
        requests = claimed + list(extra_requests or [])
        used = control.requests_used_since(now - timedelta(hours=24))
        plan = build_plan(
            now=now,
            config=config,
            profiles=profiles,
            states=states,
            requests=requests,
            requests_used_24h=used,
            max_days_old_cap=settings.max_days_old_cap,
        )
        for request_id, reason in plan.failed_requests.items():
            if any(r.id == request_id for r in claimed):
                control.finish_request(request_id, "failed", reason)

    result = plan.as_dict()
    result["now"] = now.isoformat()
    result["claimed_requests"] = [
        {"id": r.id, "kind": r.kind} for r in claimed if r.id not in plan.failed_requests
    ]
    log.info(
        "План: заданий %s (%s), пропущено %s, пересчёт dbt=%s, заявок %s, бюджет API %s",
        len(plan.jobs),
        ", ".join(f"{j.profile_name} [{j.reason}]" for j in plan.jobs) or "—",
        len(plan.skipped),
        plan.run_dbt,
        len(result["claimed_requests"]),
        plan.budget_remaining,
    )
    return result


def run_job(settings: Settings, dsn: str, job: dict[str, Any], *, dag_run_id: str) -> dict:
    """Загрузка одного задания в его окне; идемпотентна."""
    job_settings = replace(settings, max_requests_per_run=int(job["max_requests"]))
    window = Window(parse_ts(job["window_start"]), parse_ts(job["window_end"]))
    query = SearchQuery.from_dict(job["query"])
    request_ids = job.get("run_request_ids") or []
    with RawStore(dsn, application_name=f"load:{job['profile_id']}:{dag_run_id}"[:60]) as store:
        stats = run_ingestion(
            job_settings,
            window,
            store=store,
            dag_run_id=dag_run_id,
            queries=[query],
            profile_id=int(job["profile_id"]),
            run_request_id=request_ids[0] if request_ids else None,
            ensure_schema=False,  # схему уже проверил plan_tick
        )
    return stats.as_dict()


def finalize(
    dsn: str,
    plan: dict[str, Any],
    *,
    dag_run_id: str,
    dbt_ok: bool,
    failed_tasks: list[str] | None = None,
) -> dict[str, Any]:
    """Закрывает заявки прогона и проверяет, что каждое задание загрузилось."""
    failed_tasks = failed_tasks or []
    planned = {int(j["profile_id"]): j for j in plan.get("jobs", [])}
    with RawStore(dsn, application_name=f"finalize:{dag_run_id}"[:60]) as store:
        conn = store.connect()
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                select search_profile_id, sum(inserted), bool_or(truncated), sum(unique_fetched)
                from raw.load_runs
                where dag_run_id = %s and status = 'success' and search_profile_id = any(%s)
                group by search_profile_id
                """,
                (dag_run_id, list(planned) or [-1]),
            )
            loaded = {row[0]: (int(row[1]), bool(row[2]), int(row[3])) for row in cur.fetchall()}
            cur.execute(
                """
                select distinct on (search_profile_id) search_profile_id, error
                from raw.load_runs
                where dag_run_id = %s and status = 'failed' and search_profile_id = any(%s)
                order by search_profile_id, load_id desc
                """,
                (dag_run_id, list(planned) or [-1]),
            )
            errors = {row[0]: (row[1] or "").strip() for row in cur.fetchall()}

        failed_profiles = sorted(set(planned) - set(loaded))
        skipped_by_request: dict[int, list[int]] = {}
        for item in plan.get("skipped", []):
            for req_id in item.get("run_request_ids", []):
                skipped_by_request.setdefault(int(req_id), []).append(int(item["profile_id"]))
        control = ControlStore(store)
        statuses: dict[int, str] = {}
        for request in plan.get("claimed_requests", []):
            request_id = int(request["id"])
            mine = [p for p, j in planned.items() if request_id in j.get("run_request_ids", [])]
            problems = []
            bad = [
                planned[p]["profile_name"] + (f" ({errors[p][:200]})" if errors.get(p) else "")
                for p in mine
                if p in failed_profiles
            ]
            if bad:
                problems.append("не загрузились: " + ", ".join(bad))
            skipped = skipped_by_request.get(request_id, [])
            if skipped:
                ids = ", ".join(f"#{p}" for p in skipped)
                problems.append(f"пропущены из-за дневного лимита API задания {ids}")
            if not dbt_ok:
                problems.append("dbt не отработал: " + (", ".join(failed_tasks) or "см. Airflow"))
            parts = []
            for p in mine:
                if p in loaded:
                    inserted, truncated, found = loaded[p]
                    note = " (окно покрыто частично — лимит)" if truncated else ""
                    parts.append(
                        f"«{planned[p]['profile_name']}»: найдено вакансий {found}, "
                        f"новых версий {inserted}{note}"
                    )
            if dbt_ok:
                parts.append("скоринг пересчитан")
            status = "failed" if problems else "success"
            message = "; ".join(x for x in problems + parts if x) or "готово"
            control.finish_request(request_id, status, message)
            statuses[request_id] = status

    ok = not failed_profiles and dbt_ok
    return {"ok": ok, "failed_profiles": failed_profiles, "loaded": loaded, "requests": statuses}


def run_tick_inline(
    settings: Settings,
    dsn: str,
    *,
    now: datetime | None = None,
    profile_id: int | None = None,
    lookback_hours: int | None = None,
    claim: bool = False,
) -> dict[str, Any]:
    """Тик без Airflow: план и загрузки последовательно, без dbt."""
    now = now or datetime.now(timezone.utc)
    run_id = f"cli__{now.strftime('%Y%m%dT%H%M%S')}"
    extra = []
    if profile_id is not None:
        # заявка только в памяти: в control.run_requests ничего не пишется
        extra.append(
            RunRequest(id=0, kind="scrape", profile_id=profile_id, lookback_hours=lookback_hours)
        )
    plan = plan_tick(settings, dsn, now=now, dag_run_id=run_id, claim=claim, extra_requests=extra)
    if profile_id is not None:
        plan["jobs"] = [j for j in plan["jobs"] if j["profile_id"] == profile_id]
    results = []
    for job in plan["jobs"]:
        try:
            results.append(run_job(settings, dsn, job, dag_run_id=run_id))
        except Exception as exc:  # noqa: BLE001 — одно задание не останавливает остальные
            log.exception("Задание %s упало", job["profile_name"])
            results.append({"search_profile_id": job["profile_id"], "error": str(exc)})
    return {"run_id": run_id, "plan": plan, "results": results}
