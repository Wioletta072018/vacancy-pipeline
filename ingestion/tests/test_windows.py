from datetime import datetime, timedelta, timezone

import pytest

from vacancy_ingest.windows import Window, cli_window, parse_ts, to_api_ts

UTC = timezone.utc


def test_explicit_bounds():
    w = cli_window("2026-11-01T00:00:00Z", "2026-11-02T00:00:00Z", lookback=timedelta(hours=1))
    assert w == Window(datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 11, 2, tzinfo=UTC))


def test_only_one_bound_is_an_error():
    with pytest.raises(ValueError, match="обе границы"):
        cli_window("2026-11-01T00:00:00Z", None, lookback=timedelta(hours=1))


def test_default_is_lookback_until_now():
    now = datetime(2026, 11, 13, 12, 30, 15, 999, tzinfo=UTC)
    w = cli_window(None, None, lookback=timedelta(hours=24), now=now)
    assert w.end == now.replace(microsecond=0)
    assert w.end - w.start == timedelta(hours=24)


def test_naive_datetimes_rejected():
    with pytest.raises(ValueError):
        Window(datetime(2026, 1, 1), datetime(2026, 1, 2))


def test_empty_window_rejected():
    t = datetime(2026, 1, 1, tzinfo=UTC)
    with pytest.raises(ValueError, match="Пустое окно"):
        Window(t, t)


def test_parse_ts_defaults_to_utc():
    assert parse_ts("2026-11-12T03:00:00") == datetime(2026, 11, 12, 3, tzinfo=UTC)
    assert parse_ts("2026-11-12T03:00:00Z") == datetime(2026, 11, 12, 3, tzinfo=UTC)


def test_api_ts_format_is_utc_z():
    plus3 = timezone(timedelta(hours=3))
    assert to_api_ts(datetime(2026, 11, 12, 3, tzinfo=plus3)) == "2026-11-12T00:00:00Z"
