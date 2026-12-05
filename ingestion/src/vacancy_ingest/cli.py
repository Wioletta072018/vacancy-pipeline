from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from .config import Settings
from .db import RawStore
from .pipeline import run_ingestion
from .query import SearchQuery
from .runner import plan_tick, run_tick_inline
from .windows import cli_window, parse_ts


def _now(value: str | None) -> datetime:
    return parse_ts(value) if value else datetime.now(timezone.utc)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="vacancy-ingest",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--dsn", default=os.environ.get("DWH_DSN"), help="libpq DSN (или DWH_DSN)")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("ensure-schema", help="создать/обновить таблицы raw-слоя")

    plan = sub.add_parser("plan", help="план тика по заданиям из админки (только чтение)")
    plan.add_argument("--now", help="момент тика, ISO 8601 (по умолчанию сейчас)")

    run = sub.add_parser("run", help="тик без Airflow: загрузить задания, которым пора")
    run.add_argument("--now", help="момент тика, ISO 8601 (по умолчанию сейчас)")
    run.add_argument("--profile-id", type=int, help="только это задание, вне расписания")
    run.add_argument("--lookback-hours", type=int, help="окно: последние N часов")

    load = sub.add_parser("load", help="разовая загрузка без поискового задания")
    load.add_argument("--country", action="append", help="код страны (можно несколько раз)")
    load.add_argument("--what", help="ключевые слова (по умолчанию ADZUNA_WHAT)")
    load.add_argument("--where", help="город или регион")
    load.add_argument("--category", help="категория Adzuna (по умолчанию ADZUNA_CATEGORY)")
    load.add_argument("--start", help="начало окна, ISO 8601 (по умолчанию now - lookback)")
    load.add_argument("--end", help="конец окна, ISO 8601")
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not args.dsn:
        print("Не задан DSN: --dsn или DWH_DSN", file=sys.stderr)
        return 2

    settings = Settings.from_env()
    if args.command == "plan":
        result = plan_tick(
            settings, args.dsn, now=_now(args.now), dag_run_id="cli-plan", claim=False
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    if args.command == "run":
        result = run_tick_inline(
            settings,
            args.dsn,
            now=_now(args.now),
            profile_id=args.profile_id,
            lookback_hours=args.lookback_hours,
        )
        print(json.dumps(result["results"], ensure_ascii=False))
        return 1 if any("error" in r for r in result["results"]) else 0

    with RawStore(args.dsn) as store:
        if args.command == "ensure-schema":
            store.ensure_schema()
            return 0
        window = cli_window(
            args.start, args.end, lookback=timedelta(hours=settings.default_lookback_hours)
        )
        if args.country:
            settings = replace(settings, countries=tuple(c.lower() for c in args.country))
        if args.what is not None:
            settings = replace(settings, what=args.what or None)
        if args.category is not None:
            settings = replace(settings, category=args.category or None)
        queries = [replace(q, where=args.where) for q in SearchQuery.from_settings(settings)]
        stats = run_ingestion(settings, window, store=store, queries=queries)
        print(json.dumps(stats.as_dict(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
