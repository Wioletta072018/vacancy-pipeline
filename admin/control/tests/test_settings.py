from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ADMIN_DIR = Path(__file__).resolve().parents[2]
KEYS = ("ALLOWED_HOSTS", "CSRF_TRUSTED_ORIGINS", "HTTPS", "AIRFLOW_UI_URL")


def load(**env: str) -> dict:
    clean = {
        k: v for k, v in os.environ.items() if not k.startswith(("DJANGO_", "PUBLIC_", "AIRFLOW_"))
    }
    clean.update({"DJANGO_SECRET_KEY": "t", **env})
    code = (
        "import json, vacancy_admin.settings as s;"
        f"print(json.dumps({{k: getattr(s, k, None) for k in {KEYS!r}}}))"
    )
    out = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ADMIN_DIR,
        env=clean,
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(out.stdout)


def test_defaults_are_local_http():
    s = load()
    assert s["HTTPS"] is False
    assert s["ALLOWED_HOSTS"] == ["localhost", "127.0.0.1", "admin"]
    assert s["CSRF_TRUSTED_ORIGINS"] == ["http://localhost:8081"]
    assert s["AIRFLOW_UI_URL"] == "http://localhost:8080"


def test_public_domain_turns_on_https_and_hosts():
    s = load(PUBLIC_DOMAIN="Example.org.", AIRFLOW_UI_URL="", DJANGO_HTTPS="")
    assert s["HTTPS"] is True
    assert "admin.example.org" in s["ALLOWED_HOSTS"]
    assert "https://admin.example.org" in s["CSRF_TRUSTED_ORIGINS"]
    assert "http://localhost:8081" in s["CSRF_TRUSTED_ORIGINS"]  # SSH-туннель остаётся
    assert s["AIRFLOW_UI_URL"] == "https://airflow.example.org"


def test_explicit_values_win():
    s = load(
        PUBLIC_DOMAIN="example.org", DJANGO_HTTPS="0", AIRFLOW_UI_URL="https://af.example.net/"
    )
    assert s["HTTPS"] is False
    assert s["AIRFLOW_UI_URL"] == "https://af.example.net"


def test_airflow_port_from_env_without_domain():
    assert load(AIRFLOW_HOST_PORT="18080")["AIRFLOW_UI_URL"] == "http://localhost:18080"
