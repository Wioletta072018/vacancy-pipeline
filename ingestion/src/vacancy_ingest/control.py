from __future__ import annotations

import logging
from datetime import datetime, timedelta

from .db import RawStore
from .planner import PipelineConfig, Profile, ProfileState, RunRequest

log = logging.getLogger(__name__)

TRIGGER_LOST_AFTER = timedelta(minutes=30)  # triggered, но прогон так и не стартовал
RUN_STALE_AFTER = timedelta(hours=6)  # running без итога: воркер или контейнер убит


class ControlStore:
    def __init__(self, store: RawStore) -> None:
        self._store = store

    def load_config(self) -> PipelineConfig:
        conn = self._store.connect()
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                select scheduler_enabled, daily_request_budget, max_requests_per_run,
                       initial_lookback_days, overlap_minutes
                from control.pipeline_settings
                order by id
                limit 1
                """
            )
            row = cur.fetchone()
        if row is None:
            log.warning("control.pipeline_settings пуста — используются настройки по умолчанию")
            return PipelineConfig()
        return PipelineConfig(*row)

    def load_profiles(self) -> list[Profile]:
        conn = self._store.connect()
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                select id, name, country, nullif(what, ''), nullif(what_exclude, ''),
                       nullif(location, ''), nullif(category, ''), interval_hours, max_pages,
                       enabled
                from control.search_profiles
                order by id
                """
            )
            return [Profile(*row) for row in cur.fetchall()]

    def load_states(self) -> dict[int, ProfileState]:
        conn = self._store.connect()
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                select search_profile_id,
                       max(window_end) filter (where status = 'success'),
                       max(window_end) filter (where status = 'success' and not truncated),
                       max(finished_at) filter (where status = 'success'),
                       max(coalesce(finished_at, started_at)) filter (where status = 'failed')
                from raw.load_runs
                where search_profile_id is not null
                group by search_profile_id
                """
            )
            states = {}
            for profile_id, success_end, complete_end, success_at, failed_at in cur.fetchall():
                failure = (
                    failed_at if failed_at and (not success_at or failed_at > success_at) else None
                )
                states[profile_id] = ProfileState(success_end, complete_end, failure)
            return states

    def requests_used_since(self, since: datetime) -> int:
        conn = self._store.connect()
        with conn, conn.cursor() as cur:
            cur.execute(
                "select coalesce(sum(requests), 0) from raw.load_runs where started_at >= %s",
                (since,),
            )
            return int(cur.fetchone()[0])

    def housekeeping(self) -> dict[str, int]:
        """Закрывает загрузки и заявки, оставшиеся в running после аварии."""
        conn = self._store.connect()
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                update raw.load_runs
                set status = 'failed', finished_at = now(),
                    error = coalesce(error, 'прервана: процесс завершился без итогового статуса')
                where status = 'running' and started_at < now() - %s
                """,
                (RUN_STALE_AFTER,),
            )
            stale_loads = cur.rowcount
            cur.execute(
                """
                update control.run_requests
                set status = 'failed', finished_at = now(), message = %s
                where status = 'running' and started_at < now() - %s
                """,
                (
                    f"прогон прерван: нет итогового статуса за {_hours(RUN_STALE_AFTER)} ч",
                    RUN_STALE_AFTER,
                ),
            )
            stale_requests = cur.rowcount
        if stale_loads or stale_requests:
            log.warning(
                "Прибрано после аварий: загрузок %s, заявок %s", stale_loads, stale_requests
            )
        return {"stale_loads": stale_loads, "stale_requests": stale_requests}

    def claim_requests(
        self, dag_run_id: str, own_request_id: int | None = None
    ) -> list[RunRequest]:
        """Своя заявка (из conf прогона) и брошенные: queued дольше минуты, потерянные triggered."""
        conn = self._store.connect()
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                update control.run_requests as r
                set status = 'running', started_at = now(), airflow_dag_run_id = %(run_id)s,
                    message = ''
                where r.id in (
                    select id from control.run_requests
                    where (id = %(own)s and status in ('queued', 'triggered'))
                       or (status = 'queued' and requested_at < now() - interval '1 minute')
                       or (status = 'triggered' and triggered_at < now() - %(lost)s)
                    order by id
                    for update skip locked
                )
                returning r.id, r.kind, r.scope, r.profile_id, r.lookback_hours
                """,
                {"run_id": dag_run_id, "own": own_request_id, "lost": TRIGGER_LOST_AFTER},
            )
            rows = cur.fetchall()
        return [RunRequest(*row) for row in sorted(rows)]

    def finish_request(self, request_id: int, status: str, message: str) -> None:
        conn = self._store.connect()
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                update control.run_requests
                set status = %s, message = %s, finished_at = now()
                where id = %s and status = 'running'
                """,
                (status, message[:2000], request_id),
            )


def _hours(delta: timedelta) -> int:
    return int(delta.total_seconds() // 3600)
