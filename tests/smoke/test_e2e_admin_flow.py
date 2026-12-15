import uuid

import pytest

from conftest import wait_for

pytestmark = [pytest.mark.e2e, pytest.mark.usefixtures("e2e_enabled")]

PROFILES = "/admin/control/searchprofile/"
SCORES = "/admin/control/scoredvacancy/"
REQUESTS = "/admin/control/runrequest/"


def profile_form(name: str, interval: int) -> dict:
    return {
        "name": name,
        "enabled": "on",
        "country": "gb",
        "what": "data engineer",
        "what_exclude": "",
        "location": "",
        "category": "it-jobs",
        "interval_hours": str(interval),
        "max_pages": "2",
        "scoring_model": "",  # модель по умолчанию
        "salary_target": "70000",
    }


@pytest.fixture
def profile(admin):
    name = f"smoke-{uuid.uuid4().hex[:8]}"
    response = admin.post(f"{PROFILES}add/", profile_form(name, interval=24), allow_redirects=False)
    assert response.status_code == 302, "задание не создалось — ошибка формы"
    ids = admin.ids(admin.get(PROFILES, params={"q": name}).text, "searchprofile")
    assert len(ids) == 1
    yield {"id": ids[0], "name": name}
    admin.post(f"{PROFILES}{ids[0]}/delete/", {"post": "yes"})  # уборка при любом исходе


def wait_request(admin, request_id: int, timeout: float) -> dict:
    def finished():
        data = admin.get(f"/api/run-requests/{request_id}").json()
        return data if data["status"] in ("success", "failed", "cancelled") else None

    return wait_for(finished, timeout, what=f"завершение заявки #{request_id}")


def test_operator_flow(admin, profile, timeout):
    # 1. «Запустить сейчас» со страницы задания, окно — последние 72 часа
    response = admin.post(
        f"{PROFILES}{profile['id']}/run/",
        {"lookback_hours": "72"},
        referer=f"{PROFILES}{profile['id']}/change/",
        allow_redirects=False,
    )
    assert response.status_code == 302
    request_id = int(response.headers["Location"].rstrip("/").split("/")[-2])

    result = wait_request(admin, request_id, timeout)
    assert result["status"] == "success", result
    assert "найдено вакансий" in result["message"] and "скоринг пересчитан" in result["message"]

    # 2. Вакансии задания с баллами — в админке
    page = admin.get(SCORES, params={"profile": profile["id"]})
    assert page.status_code == 200
    score_ids = admin.selected(page.text)
    assert score_ids, "у задания нет вакансий со скорингом"

    # 3. Скрыть лучшую вакансию → создаётся пересчёт скоринга
    admin.action(SCORES, "hide", score_ids[:1])
    hidden = admin.get(SCORES, params={"profile": profile["id"], "hidden": "yes"})
    assert admin.selected(hidden.text) == score_ids[:1]
    rescore_ids = admin.ids(
        admin.get(REQUESTS, params={"kind__exact": "rescore"}).text, "runrequest"
    )
    assert rescore_ids
    rescore = wait_request(admin, max(rescore_ids), timeout)
    assert rescore["status"] == "success", rescore

    # вернуть вакансию, чтобы не оставлять следов
    admin.action(SCORES, "unhide", score_ids[:1])

    # 4. Интервал скрапинга меняется в админке
    response = admin.post(
        f"{PROFILES}{profile['id']}/change/",
        profile_form(profile["name"], interval=6),
        allow_redirects=False,
    )
    assert response.status_code == 302
    detail = admin.get(f"{PROFILES}{profile['id']}/change/").text
    assert 'name="interval_hours" value="6"' in detail

    # 5. Удаление задания
    response = admin.post(
        f"{PROFILES}{profile['id']}/delete/", {"post": "yes"}, allow_redirects=False
    )
    assert response.status_code == 302
    remaining = admin.get(PROFILES, params={"q": profile["name"]}).text
    assert admin.ids(remaining, "searchprofile") == []
