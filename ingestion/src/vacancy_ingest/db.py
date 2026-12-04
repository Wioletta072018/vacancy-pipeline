from __future__ import annotations

import logging
from collections.abc import Sequence
from importlib import resources
from typing import TYPE_CHECKING, Any

import psycopg2
import psycopg2.extras
from tenacity import Retrying, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

from .payload import VersionRow

if TYPE_CHECKING:
    from .pipeline import LoadStats
    from .windows import Window

log = logging.getLogger(__name__)

_SCHEMA_LOCK_KEY = 815_002  # pg_advisory_xact_lock: DDL не выполняется параллельно

INSERT_VERSIONS_SQL = """
    insert into raw.adzuna_job_versions
        (country_code, job_id, payload_hash, payload, source_created_at, load_id)
    values %s
    on conflict (country_code, job_id, payload_hash) do nothing
    returning job_id
"""


def schema_sql() -> str:
    return resources.files("vacancy_ingest").joinpath("sql/001_raw_schema.sql").read_text("utf-8")


class RawStore:
    """Каждая страница пишется отдельной транзакцией: после падения ретрай дольёт остальное."""

    def __init__(
        self, dsn: str, *, connect_attempts: int = 5, application_name: str = "vacancy-ingest"
    ):
        self._dsn = dsn
        self._connect_attempts = connect_attempts
        self._application_name = application_name
        self._conn: psycopg2.extensions.connection | None = None

    def connect(self) -> psycopg2.extensions.connection:
        if self._conn is not None and not self._conn.closed:
            return self._conn
        retrying = Retrying(
            stop=stop_after_attempt(self._connect_attempts),
            wait=wait_exponential_jitter(initial=1, max=20),
            retry=retry_if_exception_type(psycopg2.OperationalError),
            reraise=True,
        )
        self._conn = retrying(
            psycopg2.connect, self._dsn, application_name=self._application_name, connect_timeout=10
        )
        return self._conn

    def close(self) -> None:
        if self._conn is not None and not self._conn.closed:
            self._conn.close()
        self._conn = None

    def __enter__(self) -> RawStore:
        self.connect()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def ensure_schema(self) -> None:
        conn = self.connect()
        with conn, conn.cursor() as cur:
            cur.execute("select pg_advisory_xact_lock(%s)", (_SCHEMA_LOCK_KEY,))
            cur.execute(schema_sql())

    def start_run(
        self,
        source: str,
        dag_run_id: str | None,
        window: Window,
        countries: Sequence[str],
        *,
        profile_id: int | None = None,
        run_request_id: int | None = None,
        query: dict | None = None,
    ) -> int:
        conn = self.connect()
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                insert into raw.load_runs (source, dag_run_id, window_start, window_end, countries,
                                           search_profile_id, run_request_id, query)
                values (%s, %s, %s, %s, %s, %s, %s, %s)
                returning load_id
                """,
                (
                    source,
                    dag_run_id,
                    window.start,
                    window.end,
                    list(dict.fromkeys(countries)),
                    profile_id,
                    run_request_id,
                    psycopg2.extras.Json(query) if query is not None else None,
                ),
            )
            return int(cur.fetchone()[0])

    def finish_run(
        self, load_id: int, status: str, stats: LoadStats, error: str | None = None
    ) -> None:
        try:
            conn = self.connect()
            conn.rollback()  # после ошибки БД транзакция может быть в состоянии aborted
        except psycopg2.Error:
            self.close()
            conn = self.connect()
        with conn, conn.cursor() as cur:
            cur.execute(
                """
                update raw.load_runs
                set status = %s, finished_at = now(), requests = %s, pages = %s,
                    api_count = %s, fetched = %s, in_window = %s, unique_fetched = %s,
                    inserted = %s, skipped = %s, invalid = %s, truncated = %s, error = %s,
                    stop_reasons = %s
                where load_id = %s
                """,
                (
                    status,
                    stats.requests,
                    stats.pages,
                    stats.api_count,
                    stats.fetched,
                    stats.in_window,
                    stats.unique_fetched,
                    stats.inserted,
                    stats.skipped,
                    stats.invalid,
                    stats.truncated,
                    error,
                    stats.stop_reasons or None,
                    load_id,
                ),
            )

    def upsert_hits(self, profile_id: int, load_id: int, rows: Sequence[VersionRow]) -> None:
        """Связь «задание → вакансия»; повтор сдвигает last_seen_at."""
        keys = sorted({(r.country_code, r.job_id) for r in rows})
        if not keys:
            return
        conn = self.connect()
        with conn, conn.cursor() as cur:
            psycopg2.extras.execute_values(
                cur,
                """
                insert into raw.search_hits
                    (search_profile_id, country_code, job_id, first_load_id, last_load_id)
                values %s
                on conflict (search_profile_id, country_code, job_id)
                do update set last_load_id = excluded.last_load_id, last_seen_at = now()
                """,
                [(profile_id, country, job_id, load_id, load_id) for country, job_id in keys],
                page_size=len(keys),
            )

    def insert_versions(self, load_id: int, rows: Sequence[VersionRow]) -> int:
        """Возвращает число новых версий."""
        if not rows:
            return 0
        conn = self.connect()
        with conn, conn.cursor() as cur:
            inserted = psycopg2.extras.execute_values(
                cur,
                INSERT_VERSIONS_SQL,
                [
                    (
                        r.country_code,
                        r.job_id,
                        r.payload_hash,
                        r.payload_json,
                        r.source_created_at,
                        load_id,
                    )
                    for r in rows
                ],
                template="(%s, %s, %s, %s::jsonb, %s, %s)",
                page_size=len(rows),
                fetch=True,
            )
        return len(inserted)
