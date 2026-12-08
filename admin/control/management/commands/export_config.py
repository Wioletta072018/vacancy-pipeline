from pathlib import Path

from django.core.management.base import BaseCommand

from control.config_io import dump_yaml, export_config


class Command(BaseCommand):
    help = "Выгрузить конфигурацию админки в YAML (stdout или файл)"

    def add_arguments(self, parser):
        parser.add_argument("path", nargs="?", help="куда записать (по умолчанию stdout)")

    def handle(self, *args, path=None, **options):
        text = dump_yaml(export_config())
        if path:
            Path(path).write_text(text, encoding="utf-8")
            self.stdout.write(self.style.SUCCESS(f"Записано в {path}"))
        else:
            self.stdout.write(text, ending="")
