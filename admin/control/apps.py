from django.apps import AppConfig
from django.db.models.signals import post_migrate


class ControlConfig(AppConfig):
    name = "control"
    verbose_name = "Пайплайн вакансий"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self) -> None:
        from . import signals

        post_migrate.connect(signals.ensure_groups, sender=self)
