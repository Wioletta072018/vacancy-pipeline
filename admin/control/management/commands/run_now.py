from __future__ import annotations

import time

from django.core.management.base import BaseCommand, CommandError

from control import services
from control.models import RunRequest, SearchProfile

MAX_LOOKBACK_HOURS = 720


class Command(BaseCommand):
    help = "Запустить задания сейчас (как кнопка в админке) и при желании дождаться итога"

    def add_arguments(self, parser):
        parser.add_argument("--profile", help="имя или id задания; без него — все включённые")
        parser.add_argument(
            "--hours", type=int, help="окно в часах (по умолчанию — от прошлой загрузки)"
        )
        parser.add_argument(
            "--wait", type=int, default=0, help="сколько секунд ждать итога; 0 — не ждать"
        )

    def handle(self, *args, profile=None, hours=None, wait=0, **options):
        if hours is not None and not 0 < hours <= MAX_LOOKBACK_HOURS:
            raise CommandError(f"--hours: от 1 до {MAX_LOOKBACK_HOURS}")
        if profile:
            lookup = {"pk": int(profile)} if profile.isdigit() else {"name": profile}
            target = SearchProfile.objects.filter(**lookup).first()
            if target is None:
                raise CommandError(f"Нет задания «{profile}»")
            request = services.submit_run(profile=target, lookback_hours=hours)
        else:
            if not SearchProfile.objects.filter(enabled=True).exists():
                raise CommandError(
                    "Нет включённых заданий — добавьте их в админке или make config-import"
                )
            request = services.submit_run(scope="all", lookback_hours=hours)
        request.refresh_from_db()
        self.stdout.write(f"Заявка #{request.pk}: {request.get_status_display()}")
        if wait <= 0:
            return

        deadline = time.monotonic() + wait
        status = request.status
        while request.status in RunRequest.ACTIVE:
            if time.monotonic() > deadline:
                raise CommandError(
                    f"Заявка #{request.pk} ещё {request.get_status_display()} — итог появится "
                    "в админке, раздел «Запуски»"
                )
            time.sleep(5)
            request.refresh_from_db()
            if request.status != status:
                status = request.status
                self.stdout.write(f"Заявка #{request.pk}: {request.get_status_display()}")
        if request.status != "success":
            raise CommandError(
                f"Заявка #{request.pk}: {request.get_status_display()}. {request.message}"
            )
        self.stdout.write(
            self.style.SUCCESS(f"Заявка #{request.pk} выполнена. {request.message}".strip())
        )
