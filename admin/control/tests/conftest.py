from __future__ import annotations

from pathlib import Path

import pytest
from django.db import connection

from control import airflow_client

REPO = Path(__file__).resolve().parents[3]

# Таблицы, которые в проде создают загрузчик (raw) и dbt (marts) — для тестов страниц админки
RAW_DDL = """
create schema if not exists raw;
create table if not exists raw.load_runs (
    load_id bigint primary key, search_profile_id bigint, run_request_id bigint,
    dag_run_id text, window_start timestamptz not null, window_end timestamptz not null,
    status text not null, started_at timestamptz not null default now(),
    finished_at timestamptz, requests integer not null default 0, pages integer not null default 0,
    fetched integer not null default 0, inserted integer not null default 0,
    skipped integer not null default 0, truncated boolean not null default false,
    error text, stop_reasons text
);
"""
MARTS_DDL = """
create schema if not exists marts;
create table if not exists marts.fct_vacancy_scores (
    score_id text primary key, search_profile_id bigint not null, profile_name text not null,
    scoring_model_name text not null, vacancy_id text not null, job_title text not null,
    employer_name text, location_name text, country_code text not null, seniority text,
    salary_from numeric(14,2), salary_to numeric(14,2), currency_code text,
    is_salary_predicted boolean, is_salary_outlier boolean, published_at timestamptz,
    vacancy_url text,
    score numeric(8,2) not null, rule_points numeric(8,2) not null,
    salary_points numeric(8,2) not null, freshness_points numeric(8,2) not null,
    matched_rules text, rank_in_profile integer not null, is_hidden boolean not null,
    duplicates_in_group integer not null, scored_at timestamptz not null default now()
);
"""


@pytest.fixture
def raw_tables(db):
    with connection.cursor() as cursor:
        cursor.execute(RAW_DDL)
    yield
    with connection.cursor() as cursor:
        cursor.execute("drop schema raw cascade")


@pytest.fixture
def marts_tables(db):
    with connection.cursor() as cursor:
        cursor.execute(MARTS_DDL)
    yield
    with connection.cursor() as cursor:
        cursor.execute("drop schema marts cascade")


class FakeAirflow:
    """Подмена клиента Airflow: запоминает запуски, умеет «лежать»."""

    def __init__(self):
        self.down = False
        self.triggered: list[tuple[dict, str]] = []

    def trigger(self, conf, run_id):
        if self.down:
            raise airflow_client.AirflowUnavailable("нет связи с Airflow: ConnectionError")
        self.triggered.append((conf, run_id))
        return run_id

    dag = "active"

    def dag_state(self):
        if self.down:
            raise airflow_client.AirflowUnavailable("DAG: ConnectionError")
        return self.dag

    def health(self):
        if self.down:
            raise airflow_client.AirflowUnavailable("health: ConnectionError")
        return {
            "scheduler": {"status": "healthy"},
            "metadatabase": {"status": "healthy"},
            "dag_processor": {"status": "healthy"},
            "triggerer": {"status": "unhealthy"},  # не используется — не влияет на статус
        }


@pytest.fixture(autouse=True)
def fake_airflow(monkeypatch):
    fake = FakeAirflow()
    monkeypatch.setattr(airflow_client, "_client", fake)
    return fake


@pytest.fixture
def config_text() -> str:
    return (REPO / "config" / "pipeline.yaml").read_text(encoding="utf-8")


@pytest.fixture
def operator(db, django_user_model):
    return django_user_model.objects.create_superuser("op", "op@example.com", "pass-12345")


@pytest.fixture
def op_client(client, operator):
    client.force_login(operator)
    return client
