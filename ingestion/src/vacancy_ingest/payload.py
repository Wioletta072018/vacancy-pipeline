from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any


def clean(obj: Any, drop_keys: frozenset[str]) -> Any:
    """Удаляет drop_keys и символы NUL (jsonb их не принимает)."""
    if isinstance(obj, dict):
        return {k: clean(v, drop_keys) for k, v in obj.items() if k not in drop_keys}
    if isinstance(obj, list):
        return [clean(v, drop_keys) for v in obj]
    if isinstance(obj, str):
        return obj.replace("\x00", "")
    return obj


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def payload_hash(canonical: str) -> str:
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def parse_source_ts(value: Any) -> datetime | None:
    """ISO 8601 из API; без смещения — UTC, неразбираемое значение — None."""
    if not isinstance(value, str) or not value.strip():
        return None
    s = value.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class VersionRow:
    country_code: str
    job_id: str
    payload_hash: str
    payload_json: str
    source_created_at: datetime | None


def build_rows(
    items: Iterable[dict],
    country: str,
    drop_keys: Iterable[str],
    volatile_keys: Iterable[str] = (),
) -> list[VersionRow]:
    """Строки для raw; повторы внутри пачки схлопываются."""
    keys = frozenset(drop_keys)
    volatile = frozenset(volatile_keys)
    rows: dict[tuple[str, str], VersionRow] = {}
    for item in items:
        cleaned = clean(item, keys)
        hashed = {k: v for k, v in cleaned.items() if k not in volatile} if volatile else cleaned
        row = VersionRow(
            country_code=country,
            job_id=str(cleaned["id"]),
            payload_hash=payload_hash(canonical_json(hashed)),
            payload_json=canonical_json(cleaned),
            source_created_at=parse_source_ts(cleaned.get("created")),
        )
        rows[(row.job_id, row.payload_hash)] = row
    return list(rows.values())
