import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Создать суперпользователя из ADMIN_USERNAME / ADMIN_PASSWORD (идемпотентно)"

    def handle(self, *args, **options):
        username = os.environ.get("ADMIN_USERNAME", "admin").strip()
        password = os.environ.get("ADMIN_PASSWORD", "")
        email = os.environ.get("ADMIN_EMAIL", "")
        if not password:
            raise CommandError("Не задан ADMIN_PASSWORD")
        user, created = get_user_model().objects.get_or_create(
            username=username,
            defaults={"email": email, "is_staff": True, "is_superuser": True},
        )
        if created or not user.check_password(password):
            user.set_password(password)  # пароль из .env главнее
            user.is_staff = user.is_superuser = user.is_active = True
            user.save()
        self.stdout.write(f"Администратор «{username}»: {'создан' if created else 'актуален'}")
