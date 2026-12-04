#!/usr/bin/env python3
from __future__ import annotations

import getpass
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ports import ROOT, read_env, write_env  # noqa: E402

DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
URL = re.compile(r"^https?://\S+$")


def ask(env, key, prompt, *, secret=False, required=False, check=None, hint="", norm=None):
    current = env.get(key, "")
    shown = ("задан" if current else "") if secret else current
    while True:
        suffix = f" [{shown}]" if shown else ""
        try:
            raw = getpass.getpass(f"{prompt}{suffix}: ") if secret else input(f"{prompt}{suffix}: ")
        except EOFError:
            raw = ""
        value = raw.strip() or current
        if norm and value:
            value = norm(value)
        if not value and not required:
            return ""
        if value and (check is None or check.match(value)):
            env[key] = value
            return value
        print(f"  {hint or 'Нужно значение'}")
        if not sys.stdin.isatty() and not raw:
            sys.exit(f"Не задано {key}")


def yes(prompt: str, default: bool) -> bool:
    try:
        raw = input(f"{prompt} [{'Д/н' if default else 'д/Н'}]: ").strip().lower()
    except EOFError:
        raw = ""
    return default if not raw else raw in ("д", "да", "y", "yes")


def adzuna(env: dict) -> None:
    print("\nКлюч Adzuna: https://developer.adzuna.com/signup (бесплатно)")
    ask(env, "ADZUNA_APP_ID", "ADZUNA_APP_ID", required=True)
    ask(env, "ADZUNA_APP_KEY", "ADZUNA_APP_KEY", secret=True, required=True)


def server(env: dict) -> None:
    print("\nДомен: сервисы откроются на admin., airflow., bi. и grafana.<домен>")
    ask(
        env,
        "PUBLIC_DOMAIN",
        "Домен, например vacancies.example.com",
        required=True,
        check=DOMAIN,
        norm=lambda v: v.lower().rstrip("."),
        hint="Домен без http:// и без пути, например vacancies.example.com",
    )
    ask(
        env,
        "ACME_EMAIL",
        "Почта для Let's Encrypt (предупреждения о сертификатах)",
        required=True,
        check=EMAIL,
        hint="Нужен адрес почты",
    )
    profiles = [p for p in env.get("COMPOSE_PROFILES", "").split(",") if p.strip()]
    env["COMPOSE_PROFILES"] = ",".join(dict.fromkeys([*profiles, "proxy"]))
    ask(env, "PROXY_ALLOW_CIDRS", "Кому открыт вход, сети через пробел (пусто — всем)")

    if yes("\nКопировать бэкапы в S3?", bool(env.get("BACKUP_S3_BUCKET"))):
        ask(env, "BACKUP_S3_BUCKET", "Бакет (создан заранее)", required=True)
        ask(env, "BACKUP_S3_PROVIDER", "Провайдер rclone: AWS, Cloudflare, Minio, Other…")
        ask(env, "BACKUP_S3_REGION", "Регион")
        ask(env, "BACKUP_S3_ENDPOINT", "Адрес S3 (для не-AWS)")
        ask(env, "BACKUP_S3_ACCESS_KEY_ID", "Access key ID")
        ask(env, "BACKUP_S3_SECRET_ACCESS_KEY", "Secret access key", secret=True)

    print("\nОповещения — можно пропустить (Enter)")
    ask(
        env,
        "ALERT_WEBHOOK_URL",
        "Вебхук Slack/Mattermost для тревог",
        check=URL,
        hint="Адрес вида https://…",
    )
    ask(
        env,
        "WATCHDOG_HEARTBEAT_URL",
        "URL пинга внешнего сервиса (healthchecks.io и т. п.)",
        check=URL,
        hint="Адрес вида https://…",
    )


def main() -> None:
    subprocess.run([sys.executable, str(ROOT / "scripts" / "init_env.py")], check=True)
    env = read_env()
    print(
        "\nКак запускаем?\n"
        "  1 — демо на этом компьютере (мок Adzuna, ключ не нужен)\n"
        "  2 — этот компьютер, реальные данные Adzuna\n"
        "  3 — сервер с доменом и HTTPS"
    )
    try:
        mode = input("Выбор [1]: ").strip() or "1"
    except EOFError:
        mode = "1"
    if mode not in ("1", "2", "3"):
        sys.exit("Нужно 1, 2 или 3")

    before = dict(env)
    if mode in ("2", "3"):
        adzuna(env)
    if mode == "3":
        server(env)
    changed = {k: v for k, v in env.items() if before.get(k) != v}
    if changed:
        write_env(changed)
        print(f"\n.env обновлён: {', '.join(sorted(changed))}")

    command = {"1": "demo", "2": "up", "3": "up"}[mode]
    if mode == "3":
        d = env["PUBLIC_DOMAIN"]
        print(
            f"\nПеред запуском: DNS-записи admin.{d}, airflow.{d}, bi.{d}, grafana.{d} → IP сервера,"
            "\nпорты 80 и 443 открыты. Копию .env сохраните вне сервера (менеджер паролей)."
        )
    if yes(f"\nЗапустить сейчас (make {command})?", True):
        sys.exit(subprocess.run(["make", command], cwd=ROOT).returncode)
    print(f"Запуск позже: make {command}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\nПрервано")
