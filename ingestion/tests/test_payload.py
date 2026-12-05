from datetime import datetime, timedelta, timezone

import pytest

from vacancy_ingest.config import Settings
from vacancy_ingest.payload import build_rows, canonical_json, clean, parse_source_ts, payload_hash


def test_hash_does_not_depend_on_key_order():
    a = {"id": "1", "salary_min": 100, "company": {"display_name": "A", "x": 1}}
    b = {"company": {"x": 1, "display_name": "A"}, "salary_min": 100, "id": "1"}
    assert payload_hash(canonical_json(a)) == payload_hash(canonical_json(b))


def test_hash_changes_when_content_changes():
    a = {"id": "1", "salary_min": 100}
    b = {"id": "1", "salary_min": 110}
    assert payload_hash(canonical_json(a)) != payload_hash(canonical_json(b))


def test_clean_drops_keys_recursively_and_nul_chars():
    raw = {
        "__CLASS__": "Job",
        "id": "1",
        "company": {"__CLASS__": "Company", "display_name": "Acme\x00 Ltd"},
        "location": {"area": ["UK", "London"], "__CLASS__": "Location"},
    }
    assert clean(raw, frozenset({"__CLASS__"})) == {
        "id": "1",
        "company": {"display_name": "Acme Ltd"},
        "location": {"area": ["UK", "London"]},
    }


def test_service_keys_do_not_create_new_version():
    """Служебные поля API не должны порождать новую версию вакансии."""
    base = {"id": "1", "salary_min": 100}
    v1 = build_rows([{**base, "__CLASS__": "Adzuna::API::Response::Job"}], "gb", ["__CLASS__"])
    v2 = build_rows([{**base, "__CLASS__": "Adzuna::API::Response::JobV2"}], "gb", ["__CLASS__"])
    assert v1[0].payload_hash == v2[0].payload_hash
    assert "__CLASS__" not in v1[0].payload_json


def test_build_rows_collapses_duplicates_and_keeps_country():
    item = {"id": 1, "salary_min": 100}
    rows = build_rows([item, dict(item), {"id": "2"}], "de", [])
    assert sorted(r.job_id for r in rows) == ["1", "2"]
    assert {r.country_code for r in rows} == {"de"}


def test_parse_source_ts_formats():
    assert parse_source_ts("2026-11-12T10:40:00Z") == datetime(
        2026, 11, 12, 10, 40, tzinfo=timezone.utc
    )
    assert parse_source_ts("2026-11-12T12:40:00+02:00").utcoffset() == timedelta(hours=2)
    assert parse_source_ts("2026-11-12T10:40:00").tzinfo == timezone.utc
    assert parse_source_ts("yesterday") is None
    assert parse_source_ts(None) is None


def test_settings_reject_unsupported_country():
    with pytest.raises(ValueError, match="не поддерживаются"):
        Settings(countries=("gb", "xx"))


def test_settings_from_env(monkeypatch):
    monkeypatch.setenv("ADZUNA_COUNTRIES", "GB, nl")
    monkeypatch.setenv("ADZUNA_WHAT", "")  # явно пусто → фильтр выключен
    monkeypatch.setenv("ADZUNA_APP_KEY", "very-secret")
    s = Settings.from_env()
    assert s.countries == ("gb", "nl")
    assert s.what is None
    assert s.category == "it-jobs"
    assert s.app_key == "very-secret" and "very-secret" not in repr(s)


def test_volatile_keys_are_stored_but_not_hashed():
    """Новый трекинговый токен при повторном запросе — не новая версия вакансии."""
    base = {"id": "1", "title": "Data Engineer", "salary_min": 100}
    first = build_rows([{**base, "adref": "token-1"}], "gb", [], ["adref"])[0]
    again = build_rows([{**base, "adref": "token-2"}], "gb", [], ["adref"])[0]
    changed = build_rows([{**base, "salary_min": 110, "adref": "token-3"}], "gb", [], ["adref"])[0]
    assert first.payload_hash == again.payload_hash
    assert first.payload_hash != changed.payload_hash
    assert '"adref":"token-1"' in first.payload_json  # в raw сохраняется
