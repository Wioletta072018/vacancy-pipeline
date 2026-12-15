import os

import pytest
import requests

from conftest import TIMEOUT, env

pytestmark = pytest.mark.smoke


def test_admin_is_healthy_and_sees_airflow(admin_url):
    shallow = requests.get(f"{admin_url}/healthz", timeout=TIMEOUT)
    assert shallow.status_code == 200 and shallow.json()["db"] == "ok"
    deep = requests.get(f"{admin_url}/healthz?deep=1", timeout=TIMEOUT).json()
    assert deep["status"] == "ok", f"админка не достучалась до Airflow: {deep}"
    assert set(deep["airflow"].values()) == {"healthy"}, deep
    assert deep.get("dag") == "active", f"DAG не загружен или на паузе: {deep}"


def test_admin_pages_for_operator(admin):
    index = admin.get("/admin/")
    assert index.status_code == 200 and "Состояние пайплайна" in index.text
    for page in (
        "/admin/control/searchprofile/",
        "/admin/control/scoringmodel/",
        "/admin/control/runrequest/",
        "/admin/control/hiddenvacancy/",
    ):
        response = admin.get(page)
        assert response.status_code == 200, page
    settings = admin.get("/admin/control/pipelinesettings/")
    assert settings.status_code == 200 and "Планировщик включён" in settings.text
    status = admin.get("/api/status").json()
    assert {"scheduler_enabled", "profiles_enabled", "api_requests_24h"} <= set(status)


def test_airflow_components_healthy():
    url = env("AIRFLOW_URL")
    if not url:
        pytest.skip("AIRFLOW_URL не задан")
    health = requests.get(f"{url}/api/v2/monitor/health", timeout=TIMEOUT).json()
    for component in ("metadatabase", "scheduler", "dag_processor"):
        assert health[component]["status"] == "healthy", health


@pytest.mark.parametrize(
    ("var", "path", "expected"),
    [
        ("METABASE_URL", "/api/health", '"ok"'),
        ("GRAFANA_URL", "/api/health", "ok"),
        ("LOKI_URL", "/ready", "ready"),
    ],
)
def test_service_health(var, path, expected):
    url = env(var)
    if not url:
        pytest.skip(f"{var} не задан")
    response = requests.get(f"{url}{path}", timeout=TIMEOUT)
    assert response.status_code == 200 and expected in response.text, response.text[:200]


def test_metabase_is_provisioned():
    """metabase-init отработал: подключение к DWH и 3 непустых дашборда в коллекции «Вакансии»."""
    url = env("METABASE_URL")
    email, password = os.environ.get("MB_ADMIN_EMAIL"), os.environ.get("MB_ADMIN_PASSWORD")
    if not (url and email and password):
        pytest.skip("METABASE_URL / MB_ADMIN_EMAIL / MB_ADMIN_PASSWORD не заданы")
    session = requests.Session()
    login = session.post(
        f"{url}/api/session", json={"username": email, "password": password}, timeout=TIMEOUT
    )
    assert login.status_code == 200, login.text[:200]
    session.headers["X-Metabase-Session"] = login.json()["id"]

    def items(payload):
        return payload.get("data", []) if isinstance(payload, dict) else payload

    databases = items(session.get(f"{url}/api/database", timeout=TIMEOUT).json())
    assert any(db["name"] == "DWH — вакансии" for db in databases)
    collection = next(
        c
        for c in items(session.get(f"{url}/api/collection", timeout=TIMEOUT).json())
        if c.get("name") == "Вакансии" and not c.get("archived")
    )
    contents = items(
        session.get(f"{url}/api/collection/{collection['id']}/items", timeout=TIMEOUT).json()
    )
    dashboards = {i["name"]: i["id"] for i in contents if i["model"] == "dashboard"}
    assert set(dashboards) == {"Рынок data-вакансий", "Скоринг вакансий", "Здоровье пайплайна"}
    for name, dashboard_id in dashboards.items():
        dashboard = session.get(f"{url}/api/dashboard/{dashboard_id}", timeout=TIMEOUT).json()
        assert dashboard.get("dashcards"), f"дашборд «{name}» пустой"
