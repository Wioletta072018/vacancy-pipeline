import json

import pytest
import requests
import responses

from control.airflow_client import AirflowClient, AirflowUnavailable

BASE = "http://airflow:8080"


@pytest.fixture
def client():
    return AirflowClient(BASE, "admin-panel", "secret", "vacancies_pipeline", timeout=1)


@responses.activate
def test_trigger_with_token_reuse(client):
    responses.post(f"{BASE}/auth/token", json={"access_token": "t1"}, status=201)
    responses.post(
        f"{BASE}/api/v2/dags/vacancies_pipeline/dagRuns", json={"dag_run_id": "admin__1"}
    )
    assert client.trigger({"run_request_id": 1}, "admin__1") == "admin__1"
    assert client.trigger({"run_request_id": 2}, "admin__2") == "admin__1"
    token_calls = [c for c in responses.calls if c.request.url.endswith("/auth/token")]
    assert len(token_calls) == 1  # токен переиспользуется
    body = json.loads(responses.calls[1].request.body)
    assert body == {"dag_run_id": "admin__1", "logical_date": None, "conf": {"run_request_id": 1}}
    assert responses.calls[1].request.headers["Authorization"] == "Bearer t1"


@responses.activate
def test_expired_token_is_refreshed_once(client):
    responses.post(f"{BASE}/auth/token", json={"access_token": "t"}, status=201)
    url = f"{BASE}/api/v2/dags/vacancies_pipeline/dagRuns"
    responses.post(url, status=401)
    responses.post(url, json={"dag_run_id": "r"})
    assert client.trigger({}, "r") == "r"


@responses.activate
def test_conflict_means_already_triggered(client):
    responses.post(f"{BASE}/auth/token", json={"access_token": "t"}, status=201)
    responses.post(f"{BASE}/api/v2/dags/vacancies_pipeline/dagRuns", status=409)
    assert client.trigger({}, "dup") == "dup"


@responses.activate
def test_errors_become_unavailable(client):
    responses.post(f"{BASE}/auth/token", body=requests.ConnectionError("refused"))
    with pytest.raises(AirflowUnavailable, match="нет связи"):
        client.trigger({}, "x")

    responses.replace(responses.POST, f"{BASE}/auth/token", status=403)
    with pytest.raises(AirflowUnavailable, match="HTTP 403"):
        client.trigger({}, "x")


def test_missing_password_fails_fast():
    with pytest.raises(AirflowUnavailable, match="AIRFLOW_API_PASSWORD"):
        AirflowClient(BASE, "u", "", "d").trigger({}, "x")


@responses.activate
def test_dag_state(client):
    responses.post(f"{BASE}/auth/token", json={"access_token": "t"}, status=201)
    url = f"{BASE}/api/v2/dags/vacancies_pipeline"
    responses.get(url, json={"dag_id": "vacancies_pipeline", "is_paused": False})
    assert client.dag_state() == "active"
    responses.replace(responses.GET, url, json={"is_paused": True})
    assert client.dag_state() == "paused"
    responses.replace(responses.GET, url, status=404)
    assert client.dag_state() == "missing"


@responses.activate
def test_non_json_answers_are_airflow_unavailable(client):
    responses.post(f"{BASE}/auth/token", body="<html>proxy error</html>", status=200)
    with pytest.raises(AirflowUnavailable, match="не JSON"):
        client.trigger({}, "admin__1")
