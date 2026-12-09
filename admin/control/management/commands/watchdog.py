from __future__ import annotations

import logging
import os
import socket
import time
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from control.watchdog import Alerter, Config, cycle, run_checks

ALIVE = Path(os.environ.get("WATCHDOG_ALIVE_FILE", "/tmp/watchdog.alive"))


class Command(BaseCommand):
    help = "Проверки стека и оповещения"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="один проход и выход")

    def handle(self, *args, once: bool = False, **options):
        logging.basicConfig(
            level=logging.INFO, format="%(asctime)s watchdog %(levelname)s %(message)s"
        )
        cfg = Config.from_env()
        prefix = f"[{os.environ.get('WATCHDOG_INSTANCE') or socket.gethostname()}]"
        webhook = os.environ.get("ALERT_WEBHOOK_URL", "")
        heartbeat = os.environ.get("WATCHDOG_HEARTBEAT_URL", "")
        interval = float(os.environ.get("WATCHDOG_INTERVAL_SECONDS", "60"))

        if once:
            results = run_checks(cfg)
            for r in results:
                status = "ok  " if r.ok else "FAIL"
                self.stdout.write(f"{status} {r.name}{' — ' + r.detail if r.detail else ''}")
            raise SystemExit(0 if all(r.ok for r in results) else 1)

        alerter = Alerter(
            fail_threshold=int(os.environ.get("WATCHDOG_FAIL_THRESHOLD", "3")),
            repeat_hours=float(os.environ.get("WATCHDOG_REPEAT_HOURS", "6")),
        )
        logging.getLogger("watchdog").info(
            "старт: проверок HTTP %d, вебхук %s, heartbeat %s",
            len(cfg.http_checks),
            "задан" if webhook else "не задан",
            "задан" if heartbeat else "не задан",
        )
        while True:
            close_old_connections()  # DWH мог перезапуститься между циклами
            try:
                cycle(cfg, alerter, prefix=prefix, webhook=webhook, heartbeat=heartbeat)
            except Exception:  # цикл не должен умирать из-за одной проверки
                logging.getLogger("watchdog").exception("цикл проверок упал")
            ALIVE.touch()
            time.sleep(interval)
