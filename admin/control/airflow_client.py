from __future__ import annotations

import logging
import threading
import time
from typing import Any

import requests
from django.conf import settings

log = logging.getLogger(__name__)


class AirflowUnavailable(Exception):
    pass


def _json(response: requests.Response, what: str) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError:
        raise AirflowUnavailable(f"{what}: ответ не JSON") from None
    if not isinstance(data, dict):
        raise AirflowUnavailable(f"{what}: неожиданный ответ")
    return data


class AirflowClient:
    TOKEN_TTL_SECONDS = 600

    def __init__(
        self,
        base_url: str | None = None,
        username: str | None = None,
        password: str | None = None,
        dag_id: str | None = None,
        timeout: float | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.base_url = (base_url or settings.AIRFLOW_API_URL).rstrip("/")
        self.username = username or settings.AIRFLOW_API_USER
        self.password = password if password is not None else settings.AIRFLOW_API_PASSWORD
        self.dag_id = dag_id or settings.AIRFLOW_DAG_ID
        self.timeout = timeout or settings.AIRFLOW_TIMEOUT_SECONDS
        self.session = session or requests.Session()
        self._token: str | None = None
        self._token_at = 0.0
        self._lock = threading.Lock()

    def _get_token(self, force: bool = False) -> str:
        with self._lock:
            fresh = time.monotonic() - self._token_at < self.TOKEN_TTL_SECONDS
            if self._token and fresh and not force:
                return self._token
            if not self.password:
                raise AirflowUnavailable("не задан AIRFLOW_API_PASSWORD")
            try:
                response = self.session.post(
                    f"{self.base_url}/auth/token",
                    json={"username": self.username, "password": self.password},
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise AirflowUnavailable(f"нет связи с Airflow: {exc.__class__.__name__}") from None
            if response.status_code not in (200, 201):
                raise AirflowUnavailable(f"вход в Airflow: HTTP {response.status_code}")
            token = _json(response, "вход в Airflow").get("access_token")
            if not token:
                raise AirflowUnavailable("вход в Airflow: нет access_token")
            self._token, self._token_at = token, time.monotonic()
            return token

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        for attempt in (1, 2):
            token = self._get_token(force=attempt == 2)
            try:
                response = self.session.request(
                    method,
                    f"{self.base_url}{path}",
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=self.timeout,
                    **kwargs,
                )
            except requests.RequestException as exc:
                raise AirflowUnavailable(f"нет связи с Airflow: {exc.__class__.__name__}") from None
            if response.status_code != 401:
                break  # 401 при первой попытке — токен истёк, берём новый
        return response

    def trigger(self, conf: dict[str, Any], run_id: str) -> str:
        response = self._request(
            "POST",
            f"/api/v2/dags/{self.dag_id}/dagRuns",
            json={"dag_run_id": run_id, "logical_date": None, "conf": conf},
        )
        if response.status_code == 409:  # прогон уже создан: повтор после таймаута ответа
            return run_id
        if response.status_code not in (200, 201):
            raise AirflowUnavailable(
                f"запуск DAG: HTTP {response.status_code} {response.text[:200]}"
            )
        return _json(response, "запуск DAG").get("dag_run_id") or run_id

    def dag_state(self) -> str:
        """active | paused | missing."""
        response = self._request("GET", f"/api/v2/dags/{self.dag_id}")
        if response.status_code == 404:
            return "missing"
        if response.status_code != 200:
            raise AirflowUnavailable(f"DAG: HTTP {response.status_code}")
        return "paused" if _json(response, "DAG").get("is_paused") else "active"

    def health(self) -> dict[str, Any]:
        """/api/v2/monitor/health, без авторизации."""
        try:
            response = self.session.get(
                f"{self.base_url}/api/v2/monitor/health", timeout=self.timeout
            )
            response.raise_for_status()
        except requests.RequestException as exc:
            raise AirflowUnavailable(f"health: {exc.__class__.__name__}") from None
        return _json(response, "health")


_client: AirflowClient | None = None


def get_client() -> AirflowClient:
    global _client
    if _client is None:
        _client = AirflowClient()
    return _client
