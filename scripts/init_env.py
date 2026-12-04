#!/usr/bin/env python3
from __future__ import annotations

import base64
import os
import secrets
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE, TARGET = ROOT / ".env.example", ROOT / ".env"


def render(line: str) -> str:
    if "__GENERATE_FERNET__" in line:
        return line.replace(
            "__GENERATE_FERNET__", base64.urlsafe_b64encode(os.urandom(32)).decode()
        )
    if "__GENERATE__" in line:
        # A1: Metabase требует в пароле букву и цифру
        return line.replace("__GENERATE__", secrets.token_hex(16) + "A1")
    if line.startswith("AIRFLOW_UID=") and hasattr(os, "getuid") and os.getuid() != 0:
        return f"AIRFLOW_UID={os.getuid()}"
    return line


def key_of(line: str) -> str | None:
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or "=" not in stripped:
        return None
    return stripped.split("=", 1)[0].strip()


def main() -> int:
    example = EXAMPLE.read_text(encoding="utf-8").splitlines()
    if not TARGET.exists():
        TARGET.write_text("\n".join(render(line) for line in example) + "\n", encoding="utf-8")
        TARGET.chmod(0o600)
        print(f"Создан {TARGET.name}. Логины и пароли: grep -E 'ADMIN_(USER|PASSWORD|EMAIL)' .env")
        return 0

    if TARGET.stat().st_mode & 0o077:
        TARGET.chmod(0o600)
        print(f"Права {TARGET.name} исправлены на 600: секреты читает только владелец")
    current = TARGET.read_text(encoding="utf-8")
    present = {key_of(line) for line in current.splitlines()}
    missing = [render(line) for line in example if key_of(line) and key_of(line) not in present]
    if not missing:
        print(".env актуален — ничего не меняю")
        return 0
    with TARGET.open("a", encoding="utf-8") as fh:
        if not current.endswith("\n"):
            fh.write("\n")
        fh.write("\n# добавлено make env из новой версии .env.example\n")
        fh.write("\n".join(missing) + "\n")
    names = ", ".join(key_of(line) for line in missing)
    print(f"В .env добавлены недостающие переменные: {names}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
