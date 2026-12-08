from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from control.config_io import ConfigError, parse


class Command(BaseCommand):
    help = "Проверить YAML по схеме без изменений в БД (для CI и pre-commit)"
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument("paths", nargs="*", default=[settings.PIPELINE_CONFIG_PATH])

    def handle(self, *args, paths, **options):
        for path in paths:
            try:
                data = parse(Path(path).read_text(encoding="utf-8"))
            except (OSError, ConfigError) as exc:
                raise CommandError(f"{path}: {exc}") from None
            self.stdout.write(
                self.style.SUCCESS(
                    f"{path}: OK — заданий {len(data.get('search_profiles', []))}, "
                    f"моделей скоринга {len(data.get('scoring_models', []))}"
                )
            )
