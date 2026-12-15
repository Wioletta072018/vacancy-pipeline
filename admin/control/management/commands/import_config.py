from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from control.config_io import ConfigError, import_config, parse
from control.models import ScoringModel, SearchProfile


class Command(BaseCommand):
    help = "Загрузить конфигурацию из YAML в админку (добавить/обновить по имени)"

    def add_arguments(self, parser):
        parser.add_argument("path", nargs="?", default=settings.PIPELINE_CONFIG_PATH)
        parser.add_argument(
            "--if-empty",
            action="store_true",
            help="только если в админке ещё нет заданий и моделей (первый старт)",
        )
        parser.add_argument("--prune", action="store_true", help="удалить то, чего нет в файле")
        parser.add_argument("--dry-run", action="store_true", help="проверить без изменений")

    def handle(self, *args, path, if_empty, prune, dry_run, **options):
        if if_empty and (SearchProfile.objects.exists() or ScoringModel.objects.exists()):
            self.stdout.write("Админка уже настроена — YAML не загружается (--if-empty)")
            return
        file = Path(path)
        if not file.exists():
            raise CommandError(f"Нет файла {file}")
        try:
            result = import_config(
                parse(file.read_text(encoding="utf-8")), prune=prune, dry_run=dry_run
            )
        except ConfigError as exc:
            raise CommandError(str(exc)) from None
        self.stdout.write(self.style.SUCCESS(f"{file.name}: {result.summary()}"))
