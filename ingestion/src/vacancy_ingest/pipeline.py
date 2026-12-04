from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import asdict, dataclass

from . import SOURCE_NAME
from .adzuna import AdzunaClient, ScanStats
from .config import Settings
from .db import RawStore
from .payload import build_rows
from .query import SearchQuery
from .windows import Window

log = logging.getLogger(__name__)


@dataclass
class LoadStats:
    load_id: int | None = None
    requests: int = 0
    pages: int = 0
    api_count: int = 0
    fetched: int = 0
    in_window: int = 0
    unique_fetched: int = 0
    inserted: int = 0
    skipped: int = 0
    invalid: int = 0
    truncated: bool = False
    search_profile_id: int | None = None
    stop_reasons: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def run_ingestion(
    settings: Settings,
    window: Window,
    *,
    store: RawStore,
    client: AdzunaClient | None = None,
    dag_run_id: str | None = None,
    queries: Sequence[SearchQuery] | None = None,
    profile_id: int | None = None,
    run_request_id: int | None = None,
    ensure_schema: bool = True,
) -> LoadStats:
    """Загружает вакансии окна по всем запросам; повтор безопасен.

    С profile_id найденные вакансии связываются с заданием в raw.search_hits (для скоринга).
    """
    client = client or AdzunaClient(settings)
    queries = list(queries) if queries is not None else SearchQuery.from_settings(settings)
    if not queries:
        raise ValueError("Нет ни одного поискового запроса")
    if ensure_schema:
        store.ensure_schema()
    load_id = store.start_run(
        SOURCE_NAME,
        dag_run_id,
        window,
        [q.country for q in queries],
        profile_id=profile_id,
        run_request_id=run_request_id,
        query=queries[0].as_dict() if len(queries) == 1 else None,
    )
    stats = LoadStats(load_id=load_id, search_profile_id=profile_id)
    seen: set[tuple[str, str]] = set()
    reasons: list[str] = []
    log.info(
        "load_id=%s: окно %s, задание=%s, запросы=%s",
        load_id,
        window,
        profile_id,
        [q.api_params() | {"country": q.country} for q in queries],
    )

    try:
        for query in queries:
            country = query.country
            scan = ScanStats()
            for page in client.iter_pages(window, country, scan, query):
                rows = build_rows(page.items, country, settings.drop_keys, settings.volatile_keys)
                inserted = store.insert_versions(load_id, rows)
                if profile_id is not None:
                    store.upsert_hits(profile_id, load_id, rows)

                stats.invalid += page.invalid
                stats.fetched += len(rows)
                stats.in_window += sum(
                    1
                    for r in rows
                    if r.source_created_at and window.start <= r.source_created_at <= window.end
                )
                stats.inserted += inserted
                stats.skipped += len(rows) - inserted
                seen.update((r.country_code, r.job_id) for r in rows)

            stats.pages += scan.pages
            stats.api_count += scan.total or 0
            stats.truncated |= not scan.window_covered
            reasons.append(f"{country}:{scan.stop_reason}")
            log.info(
                "%s: страниц=%s, остановка=%s, всего в выдаче API=%s",
                country,
                scan.pages,
                scan.stop_reason,
                scan.total,
            )

        stats.unique_fetched = len(seen)
        stats.requests = client.requests_made
        stats.stop_reasons = ",".join(reasons)
        if stats.truncated:
            log.warning("Окно покрыто не полностью (лимит страниц, запросов или глубины)")
        store.finish_run(load_id, "success", stats)
    except BaseException as exc:
        stats.unique_fetched = len(seen)
        stats.requests = client.requests_made
        stats.stop_reasons = ",".join(reasons)
        try:
            store.finish_run(
                load_id, "failed", stats, error=f"{exc.__class__.__name__}: {exc}"[:2000]
            )
        except Exception:  # noqa: BLE001 — исходная ошибка важнее
            log.exception("Не удалось записать статус failed в raw.load_runs")
        raise

    log.info("Загрузка завершена: %s", stats.as_dict())
    return stats
