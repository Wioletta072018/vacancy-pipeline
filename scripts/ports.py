#!/usr/bin/env python3
from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / ".env"
PROJECT = os.environ.get("COMPOSE_PROJECT_NAME") or "vacancies"

# переменная → (порт по умолчанию, подпись и адрес для вывода; None — не показывать)
PORTS = {
    "ADMIN_HOST_PORT": (8081, "Админка", "http://localhost:{}"),
    "AIRFLOW_HOST_PORT": (8080, "Airflow", "http://localhost:{}"),
    "METABASE_HOST_PORT": (3000, "Metabase", "http://localhost:{}"),
    "GRAFANA_HOST_PORT": (3001, "Grafana (логи)", "http://localhost:{}"),
    "DWH_HOST_PORT": (5433, "DWH (Postgres)", "localhost:{}, БД dwh"),
    "MOCK_HOST_PORT": (8000, None, None),
    "LOKI_HOST_PORT": (3100, None, None),
    "ALLOY_HOST_PORT": (12345, None, None),
}
# переменная порта → ((переменная логина, логин по умолчанию), переменная пароля)
LOGINS = {
    "ADMIN_HOST_PORT": (("ADMIN_USERNAME", "admin"), "ADMIN_PASSWORD"),
    "AIRFLOW_HOST_PORT": (("AIRFLOW_ADMIN_USER", "admin"), "AIRFLOW_ADMIN_PASSWORD"),
    "METABASE_HOST_PORT": (("MB_ADMIN_EMAIL", "admin@example.com"), "MB_ADMIN_PASSWORD"),
    "GRAFANA_HOST_PORT": ((None, "admin"), "GRAFANA_ADMIN_PASSWORD"),
    "DWH_HOST_PORT": ((None, "bi_reader"), "DWH_BI_PASSWORD"),  # только чтение витрин
}


def read_env() -> dict[str, str]:
    values = {}
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^([A-Z0-9_]+)=(.*)$", line)
            if m:
                values[m.group(1)] = m.group(2).strip()
    return values


def write_env(changes: dict[str, object]) -> None:
    lines = ENV.read_text(encoding="utf-8").splitlines() if ENV.exists() else []
    for name, port in changes.items():
        for i, line in enumerate(lines):
            if line.startswith(f"{name}="):
                lines[i] = f"{name}={port}"
                break
        else:
            lines.append(f"{name}={port}")
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")


def busy(port: int) -> bool:
    """Занят, если на 127.0.0.1 не привязаться или там уже кто-то отвечает."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return True
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def own_ports() -> set[int]:
    """Порты, которые держат запущенные контейнеры этого проекта."""
    try:
        out = subprocess.run(
            [
                "docker",
                "ps",
                "--filter",
                f"label=com.docker.compose.project={PROJECT}",
                "--format",
                "{{.Ports}}",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    return {int(p) for p in re.findall(r"127\.0\.0\.1:(\d+)->", out)}


def current(env: dict[str, str]) -> dict[str, int]:
    ports = {}
    for name, (default, _, _) in PORTS.items():
        value = env.get(name, "")
        ports[name] = int(value) if value.isdigit() else default
    return ports


def pick(ports: dict[str, int]) -> dict[str, int]:
    ours = own_ports()
    taken = set(ports.values())
    changes = {}
    for name, port in ports.items():
        if port in ours or not busy(port):
            continue
        candidate = port + 1
        while candidate in taken or candidate in ours or busy(candidate):
            candidate += 1
            if candidate > 65535:
                sys.exit(f"Не нашёл свободный порт для {name}")
        print(f"Порт {port} ({name}) занят другим процессом — беру {candidate}")
        changes[name] = candidate
        taken.add(candidate)
    return changes


def show(ports: dict[str, int], env: dict[str, str], *, passwords: bool) -> None:
    print("Адреса и логины" + (" с паролями из .env:" if passwords else " (пароли — make creds):"))
    for name, (_, label, address) in PORTS.items():
        if not label:
            continue
        (login_var, login_default), password_var = LOGINS[name]
        login = env.get(login_var, "") if login_var else ""
        line = f"  {label:<16} {address.format(ports[name]):<26} {login or login_default:<19}"
        if passwords:
            line += f"  {env.get(password_var) or '(не задан: ' + password_var + ')'}"
        print(line.rstrip())
    domain = env.get("PUBLIC_DOMAIN", "")
    if domain:
        print(
            f"Снаружи по HTTPS: https://admin.{domain}  https://airflow.{domain}  "
            f"https://bi.{domain}  https://grafana.{domain}"
        )


def open_ui(ports: dict[str, int]) -> None:
    names = ("ADMIN_HOST_PORT", "AIRFLOW_HOST_PORT", "METABASE_HOST_PORT", "GRAFANA_HOST_PORT")
    urls = [PORTS[n][2].format(ports[n]) for n in names]
    if not any(webbrowser.open_new_tab(url) for url in urls):
        print("Браузер не открылся (сервер без графики?) — адреса:", *urls, sep="\n  ")


def main() -> None:
    args = set(sys.argv[1:])
    env = read_env()
    ports = current(env)
    if "--open" in args:
        open_ui(ports)
        return
    if not args & {"--show", "--creds"}:
        changes = pick(ports)
        if changes:
            write_env(changes)
            ports.update(changes)
            print("Новые порты записаны в .env")
    if "--check" not in args:
        show(ports, env, passwords="--creds" in args)


if __name__ == "__main__":
    main()
