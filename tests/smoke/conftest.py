from __future__ import annotations

import os
import re
import time
from urllib.parse import urljoin

import pytest
import requests

TIMEOUT = 10


def env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name, default)
    return value.rstrip("/") if value else value


def wait_for(check, timeout: float, interval: float = 5, what: str = "условие"):
    """Ждёт, пока check() вернёт не-None. Сеть может моргнуть — ошибки запросов не фатальны."""
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        try:
            result = check()
            if result is not None:
                return result
        except requests.RequestException as exc:
            last_error = exc
        time.sleep(interval)
    raise AssertionError(
        f"Не дождались: {what} за {timeout:.0f} с (последняя ошибка: {last_error})"
    )


class AdminClient:
    """Работа с Django-админкой как оператор: вход, формы с CSRF, действия."""

    def __init__(self, base_url: str) -> None:
        self.base = base_url
        self.session = requests.Session()

    def url(self, path: str) -> str:
        return urljoin(self.base + "/", path.lstrip("/"))

    def _cookies_over_http(self) -> None:
        """За HTTPS-прокси cookie админки помечены Secure, а смоук ходит к ней по HTTP внутри
        сети Docker: без снятия флага requests не отправил бы сессию и CSRF-токен."""
        if self.base.startswith("http://"):
            for cookie in self.session.cookies:
                cookie.secure = False

    def get(self, path: str, **kwargs) -> requests.Response:
        self._cookies_over_http()
        return self.session.get(self.url(path), timeout=TIMEOUT, **kwargs)

    def post(self, path: str, data: dict, *, referer: str | None = None, **kwargs):
        if "csrftoken" not in self.session.cookies:
            self.get(referer or path)
        self._cookies_over_http()
        data = {**data, "csrfmiddlewaretoken": self.session.cookies["csrftoken"]}
        headers = {"Referer": self.url(referer or path)}
        return self.session.post(
            self.url(path), data=data, headers=headers, timeout=TIMEOUT, **kwargs
        )

    def login(self, username: str, password: str) -> None:
        self.get("/admin/login/")
        response = self.post(
            "/admin/login/?next=/admin/",
            {"username": username, "password": password, "next": "/admin/"},
            allow_redirects=False,
        )
        assert response.status_code == 302, "вход в админку не удался (неверный пароль?)"

    def action(self, changelist: str, action: str, ids: list[str]) -> requests.Response:
        return self.post(
            changelist,
            {
                "action": action,
                "select_across": "0",
                "index": "0",
                "_selected_action": ids,
            },
        )

    @staticmethod
    def ids(html: str, model: str) -> list[int]:
        found = (int(x) for x in re.findall(rf"/admin/control/{model}/(\d+)/change/", html))
        return list(dict.fromkeys(found))  # ссылка на объект бывает в строке не одна

    @staticmethod
    def selected(html: str) -> list[str]:
        return re.findall(r'name="_selected_action" value="([^"]+)"', html)


@pytest.fixture(scope="session")
def admin_url() -> str:
    url = env("ADMIN_URL")
    if not url:
        pytest.skip("ADMIN_URL не задан")
    return url


@pytest.fixture(scope="session")
def admin(admin_url) -> AdminClient:
    user, password = (
        os.environ.get("ADMIN_USER", "admin"),
        os.environ.get("ADMIN_PASSWORD"),
    )
    if not password:
        pytest.skip("ADMIN_PASSWORD не задан")
    client = AdminClient(admin_url)
    client.login(user, password)
    return client


@pytest.fixture(scope="session")
def e2e_enabled():
    if os.environ.get("SMOKE_E2E") != "1":
        pytest.skip("e2e выключен (SMOKE_E2E=1 — разрешить: создаёт и удаляет данные)")


@pytest.fixture(scope="session")
def timeout() -> float:
    return float(os.environ.get("SMOKE_TIMEOUT_SECONDS", "900"))
