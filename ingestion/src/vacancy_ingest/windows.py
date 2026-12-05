from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass(frozen=True)
class Window:
    start: datetime
    end: datetime

    def __post_init__(self) -> None:
        if self.start.tzinfo is None or self.end.tzinfo is None:
            raise ValueError("Границы окна должны быть timezone-aware")
        if self.start >= self.end:
            raise ValueError(f"Пустое окно: {self.start} >= {self.end}")

    def __str__(self) -> str:
        return f"[{to_api_ts(self.start)} .. {to_api_ts(self.end)}]"


def to_api_ts(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_ts(value: str) -> datetime:
    """ISO 8601; без смещения считается UTC."""
    dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def cli_window(
    start: str | None,
    end: str | None,
    *,
    lookback: timedelta,
    now: datetime | None = None,
) -> Window:
    """Окно разовой загрузки: явные границы либо последние `lookback` часов."""
    if start or end:
        if not (start and end):
            raise ValueError("Нужно задать обе границы: --start и --end")
        return Window(parse_ts(start), parse_ts(end))
    end_at = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    return Window(end_at - lookback, end_at)
