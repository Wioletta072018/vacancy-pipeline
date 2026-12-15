from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

MB_URL = os.environ.get("MB_URL", "http://localhost:3000").rstrip("/")
ADMIN_EMAIL = os.environ["MB_ADMIN_EMAIL"]
ADMIN_PASSWORD = os.environ["MB_ADMIN_PASSWORD"]
DB_NAME = "DWH — вакансии"
COLLECTION_NAME = "Вакансии"
DASHBOARDS = {
    "market": (
        "Рынок data-вакансий",
        "Публикации, зарплаты по ролям, регионы и работодатели. Источник: The Adzuna API (adzuna.co.uk)",
    ),
    "scoring": (
        "Скоринг вакансий",
        "Лучшие вакансии по поисковым заданиям и моделям скоринга из админки. "
        "Источник: The Adzuna API (adzuna.co.uk)",
    ),
    "health": (
        "Здоровье пайплайна",
        "Загрузки из Adzuna API: успешность, квота запросов, полнота окна",
    ),
}
QUERIES_DIR = Path(__file__).parent / "queries"
GRID_WIDTH = 24


def log(msg: str) -> None:
    print(f"[metabase-init] {msg}", flush=True)


class ApiError(RuntimeError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class Metabase:
    def __init__(self, url: str) -> None:
        self.url = url
        self.session: str | None = None

    def call(self, method: str, path: str, body: dict | None = None):
        headers = {"Content-Type": "application/json"}
        if self.session:
            headers["X-Metabase-Session"] = self.session
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(self.url + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            raise ApiError(exc.code, f"{method} {path} → HTTP {exc.code}: {detail}") from exc
        return json.loads(raw) if raw else None


def items(payload) -> list[dict]:
    """Список из ответа: массив или {"data": [...]}."""
    if isinstance(payload, dict):
        return payload.get("data") or []
    return payload or []


def wait_healthy(mb: Metabase, timeout: int = 600) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if (mb.call("GET", "/api/health") or {}).get("status") == "ok":
                return
        except (OSError, ApiError):
            pass
        time.sleep(5)
    raise SystemExit("Metabase не поднялся за отведённое время")


def ensure_session(mb: Metabase) -> None:
    props = mb.call("GET", "/api/session/properties")
    if not props.get("has-user-setup"):
        log("Первичная настройка Metabase")
        result = mb.call(
            "POST",
            "/api/setup",
            {
                "token": props["setup-token"],
                "user": {
                    "first_name": "Admin",
                    "last_name": "Pipeline",
                    "email": ADMIN_EMAIL,
                    "password": ADMIN_PASSWORD,
                },
                "prefs": {
                    "site_name": "Вакансии",
                    "site_locale": "ru",
                    "allow_tracking": False,
                },
            },
        )
    else:
        result = mb.call(
            "POST",
            "/api/session",
            {"username": ADMIN_EMAIL, "password": ADMIN_PASSWORD},
        )
    mb.session = result["id"]


def ensure_site_url(mb: Metabase) -> None:
    """За HTTPS-прокси: иначе Metabase запомнит адрес первого запроса (http://metabase:3000)."""
    url = os.environ.get("MB_PUBLIC_URL", "").rstrip("/")
    if not url:
        return
    try:
        mb.call("PUT", "/api/setting/site-url", {"value": url})
        log(f"Адрес сайта: {url}")
    except ApiError as exc:
        log(f"Адрес сайта не задан (не критично): {exc}")


def ensure_database(mb: Metabase) -> int:
    details = {
        "host": os.environ.get("DWH_HOST", "dwh"),
        "port": int(os.environ.get("DWH_PORT", "5432")),
        "dbname": os.environ.get("DWH_DB", "dwh"),
        "user": os.environ.get("DWH_BI_USER", "bi_reader"),
        "password": os.environ["DWH_BI_PASSWORD"],
        "ssl": False,
        "schema-filters-type": "inclusion",
        "schema-filters-patterns": "marts",
    }
    for db in items(mb.call("GET", "/api/database")):
        if db.get("name") == DB_NAME:
            mb.call("PUT", f"/api/database/{db['id']}", {"details": details})
            log(f"Подключение к DWH уже есть (id={db['id']}), реквизиты обновлены")
            return db["id"]
    # Metabase проверяет соединение перед сохранением, а DWH может ещё стартовать
    for attempt in range(1, 11):
        try:
            db = mb.call(
                "POST",
                "/api/database",
                {"engine": "postgres", "name": DB_NAME, "details": details},
            )
            log(f"Подключение к DWH создано (id={db['id']})")
            return db["id"]
        except ApiError as exc:
            if exc.status != 400 or attempt == 10:
                raise
            log(f"DWH пока недоступен (попытка {attempt}): {exc}")
            time.sleep(10)
    raise AssertionError("unreachable")


def ensure_collection(mb: Metabase) -> int:
    for coll in items(mb.call("GET", "/api/collection")):
        if coll.get("name") == COLLECTION_NAME and not coll.get("archived"):
            return coll["id"]
    coll = mb.call(
        "POST",
        "/api/collection",
        {"name": COLLECTION_NAME, "description": "Создано metabase/provision.py"},
    )
    log(f"Коллекция создана (id={coll['id']})")
    return coll["id"]


@dataclass
class Question:
    name: str
    dashboard: str
    display: str
    size_x: int
    size_y: int
    sql: str
    viz: dict


def load_questions() -> list[Question]:
    """queries/*.sql с заголовком из комментариев:
    -- name: Публикации по дням
    -- dashboard: market
    -- display: line
    -- size: 12x6
    -- viz: {"graph.dimensions": ["day"], "graph.metrics": ["vacancies"]}
    """
    questions = []
    for path in sorted(QUERIES_DIR.glob("*.sql")):
        meta, body = {}, []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("-- ") and ":" in line and not body:
                key, _, value = line[3:].partition(":")
                meta[key.strip()] = value.strip()
            else:
                body.append(line)
        size_x, size_y = (int(v) for v in meta.get("size", "12x6").split("x"))
        questions.append(
            Question(
                name=meta["name"],
                dashboard=meta["dashboard"],
                display=meta.get("display", "table"),
                size_x=size_x,
                size_y=size_y,
                sql="\n".join(body).strip(),
                viz=json.loads(meta.get("viz", "{}")),
            )
        )
    return questions


def collection_items(mb: Metabase, collection_id: int, model: str) -> dict[str, int]:
    found = items(mb.call("GET", f"/api/collection/{collection_id}/items?models={model}"))
    return {item["name"]: item["id"] for item in found}


def ensure_card(mb: Metabase, q: Question, db_id: int, collection_id: int, existing: dict) -> int:
    body = {
        "name": q.name,
        "type": "question",
        "display": q.display,
        "visualization_settings": q.viz,
        "collection_id": collection_id,
        "dataset_query": {
            "database": db_id,
            "type": "native",
            "native": {"query": q.sql},
        },
    }
    if q.name in existing:
        mb.call("PUT", f"/api/card/{existing[q.name]}", body)
        return existing[q.name]
    return mb.call("POST", "/api/card", body)["id"]


def layout(questions: list[tuple[Question, int]]) -> list[dict]:
    """Сетка в 24 колонки: слева направо с переносом."""
    dashcards, row, col, row_height = [], 0, 0, 0
    for i, (q, card_id) in enumerate(questions, start=1):
        if col + q.size_x > GRID_WIDTH:
            row, col, row_height = row + row_height, 0, 0
        dashcards.append(
            {
                "id": -i,
                "card_id": card_id,
                "row": row,
                "col": col,
                "size_x": q.size_x,
                "size_y": q.size_y,
                "parameter_mappings": [],
                "visualization_settings": {},
            }
        )
        col += q.size_x
        row_height = max(row_height, q.size_y)
    return dashcards


def ensure_dashboard(
    mb: Metabase,
    key: str,
    cards: list[tuple[Question, int]],
    collection_id: int,
    existing: dict,
) -> None:
    name, description = DASHBOARDS[key]
    if name in existing:
        log(f"Дашборд «{name}» уже есть, раскладка не меняется (её могли править вручную)")
        return
    dash = mb.call(
        "POST",
        "/api/dashboard",
        {"name": name, "description": description, "collection_id": collection_id},
    )
    mb.call("PUT", f"/api/dashboard/{dash['id']}", {"dashcards": layout(cards)})
    log(f"Дашборд «{name}» создан (id={dash['id']}): {MB_URL}/dashboard/{dash['id']}")


def main() -> int:
    mb = Metabase(MB_URL)
    wait_healthy(mb)
    ensure_session(mb)
    ensure_site_url(mb)
    db_id = ensure_database(mb)
    try:
        mb.call("POST", f"/api/database/{db_id}/sync_schema")
    except ApiError as exc:
        log(f"Синхронизация схемы не запустилась (не критично): {exc}")

    collection_id = ensure_collection(mb)
    existing_cards = collection_items(mb, collection_id, "card")
    by_dashboard: dict[str, list[tuple[Question, int]]] = {key: [] for key in DASHBOARDS}
    failed = 0
    for q in load_questions():
        try:
            card_id = ensure_card(mb, q, db_id, collection_id, existing_cards)
            by_dashboard[q.dashboard].append((q, card_id))
        except ApiError as exc:
            failed += 1
            log(f"Вопрос «{q.name}» не создан: {exc}")

    existing_dashboards = collection_items(mb, collection_id, "dashboard")
    for key, cards in by_dashboard.items():
        if cards:
            ensure_dashboard(mb, key, cards, collection_id, existing_dashboards)

    log(f"Готово: {sum(len(c) for c in by_dashboard.values())} вопросов, ошибок: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
