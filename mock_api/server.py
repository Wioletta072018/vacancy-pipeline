from __future__ import annotations

import copy
import json
import logging
import os
import random
import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PORT = int(os.environ.get("MOCK_PORT", "8000"))
SEED = int(os.environ.get("MOCK_SEED", "42"))
N_JOBS = int(os.environ.get("MOCK_JOBS", "6000"))
DAYS = int(os.environ.get("MOCK_DAYS", "45"))
FAIL_RATE = float(os.environ.get("MOCK_FAIL_RATE", "0.05"))

log = logging.getLogger("mock-adzuna")

# страна → (домен, валюта-множитель к базе в GBP, регионы: (area, широта, долгота, вес))
COUNTRIES = {
    "gb": (
        "adzuna.co.uk",
        1.0,
        [
            (["UK", "London", "City of London"], 51.51, -0.09, 0.40),
            (["UK", "North West England", "Manchester"], 53.48, -2.24, 0.15),
            (["UK", "Scotland", "Edinburgh"], 55.95, -3.19, 0.10),
            (["UK", "West Midlands", "Birmingham"], 52.48, -1.90, 0.12),
            (["UK", "South West England", "Bristol"], 51.45, -2.59, 0.10),
            (["UK", "Yorkshire And The Humber", "Leeds"], 53.80, -1.55, 0.13),
        ],
    ),
    "de": (
        "adzuna.de",
        1.12,
        [
            (["Deutschland", "Berlin", "Berlin"], 52.52, 13.40, 0.30),
            (["Deutschland", "Bayern", "München"], 48.14, 11.58, 0.25),
            (["Deutschland", "Hamburg", "Hamburg"], 53.55, 9.99, 0.15),
            (["Deutschland", "Hessen", "Frankfurt am Main"], 50.11, 8.68, 0.15),
            (["Deutschland", "Nordrhein-Westfalen", "Köln"], 50.94, 6.96, 0.15),
        ],
    ),
    "nl": (
        "adzuna.nl",
        1.05,
        [
            (["Nederland", "Noord-Holland", "Amsterdam"], 52.37, 4.90, 0.50),
            (["Nederland", "Zuid-Holland", "Rotterdam"], 51.92, 4.48, 0.30),
            (["Nederland", "Utrecht", "Utrecht"], 52.09, 5.12, 0.20),
        ],
    ),
    "pl": (
        "adzuna.pl",
        4.2,
        [
            (["Polska", "Mazowieckie", "Warszawa"], 52.23, 21.01, 0.50),
            (["Polska", "Małopolskie", "Kraków"], 50.06, 19.94, 0.30),
            (["Polska", "Dolnośląskie", "Wrocław"], 51.11, 17.03, 0.20),
        ],
    ),
    "fr": (
        "adzuna.fr",
        1.0,
        [
            (["France", "Île-de-France", "Paris"], 48.86, 2.35, 0.55),
            (["France", "Auvergne-Rhône-Alpes", "Lyon"], 45.76, 4.84, 0.25),
            (["France", "Occitanie", "Toulouse"], 43.60, 1.44, 0.20),
        ],
    ),
    "us": (
        "adzuna.com",
        1.9,
        [
            (["US", "California", "San Francisco"], 37.77, -122.42, 0.30),
            (["US", "New York", "New York City"], 40.71, -74.01, 0.30),
            (["US", "Texas", "Austin"], 30.27, -97.74, 0.20),
            (["US", "Washington", "Seattle"], 47.61, -122.33, 0.20),
        ],
    ),
}

# (должность, базовая годовая зарплата в GBP, категория)
TITLES = [
    ("Data Engineer", 60_000, "it-jobs"),
    ("Senior Data Engineer", 80_000, "it-jobs"),
    ("Junior Data Engineer", 38_000, "it-jobs"),
    ("Lead Data Engineer", 95_000, "it-jobs"),
    ("Analytics Engineer", 62_000, "it-jobs"),
    ("Data Analyst", 42_000, "it-jobs"),
    ("Senior Data Analyst", 55_000, "it-jobs"),
    ("Graduate Data Analyst", 30_000, "it-jobs"),
    ("Data Scientist", 65_000, "it-jobs"),
    ("Senior Data Scientist", 85_000, "it-jobs"),
    ("Machine Learning Engineer", 75_000, "it-jobs"),
    ("BI Developer", 50_000, "it-jobs"),
    ("Power BI Developer", 48_000, "it-jobs"),
    ("Data Architect", 90_000, "it-jobs"),
    ("Database Administrator", 52_000, "it-jobs"),
    ("Head of Data", 110_000, "it-jobs"),
    ("Data Platform Engineer", 70_000, "it-jobs"),
    ("ETL Developer", 50_000, "it-jobs"),
    ("Data Entry Clerk", 23_000, "admin-jobs"),
    ("Data Centre Technician", 32_000, "engineering-jobs"),
]
CATEGORY_LABELS = {
    "it-jobs": "IT Jobs",
    "admin-jobs": "Admin Jobs",
    "engineering-jobs": "Engineering Jobs",
}
COMPANY_WORDS = [
    "Northwind",
    "Brightwave",
    "Bluefin",
    "Granite",
    "Lumen",
    "Meridian",
    "Orbit",
    "Quanta",
    "Riverstone",
    "Sable",
    "Tidal",
    "Vertex",
    "Willow",
    "Zephyr",
    "Cobalt",
]
COMPANY_FORMS = {
    "gb": "Ltd",
    "de": "GmbH",
    "nl": "B.V.",
    "pl": "Sp. z o.o.",
    "fr": "SAS",
    "us": "Inc.",
}
# как тот же работодатель пишется на другом джоб-борде
COMPANY_FORMS_ALT = {
    "gb": "Limited",
    "de": "GmbH & Co. KG",
    "nl": "BV",
    "pl": "sp. z o.o.",
    "fr": "S.A.S.",
    "us": "LLC",
}
TITLE_SUFFIX_ALT = {"de": " (m/w/d)", "nl": " (m/v/x)", "fr": " (H/F)", "pl": " (k/m)"}
# стек и формат работы в описании — по ним считает правила модель скоринга
SKILLS = [
    "Python",
    "SQL",
    "dbt",
    "Airflow",
    "Spark",
    "Kafka",
    "AWS",
    "GCP",
    "Azure",
    "Snowflake",
    "Tableau",
    "Power BI",
    "Looker",
    "Kubernetes",
]
WORK_MODES = ["Remote", "Hybrid", "On-site"]


def _description(job_id: str, title: str) -> str:
    # свой генератор: основной поток случайных чисел от описаний не зависит
    rng = random.Random(f"{SEED}-desc-{job_id}")
    stack = ", ".join(rng.sample(SKILLS, rng.randint(2, 5)))
    return (
        f"We are looking for a {title} to join our team… Stack: {stack}. {rng.choice(WORK_MODES)}."
    )


@dataclass
class Version:
    visible_from: datetime  # когда эта версия «появилась» в API
    payload: dict


def _salary(rng: random.Random, base: float) -> tuple[int | None, int | None, str]:
    roll = rng.random()
    if roll < 0.20:
        return None, None, "0"  # зарплата не указана — полей нет
    lo = int(base * rng.uniform(0.85, 1.15) / 1000) * 1000
    hi = lo + rng.choice([0, 5_000, 10_000, 15_000, 20_000])
    if roll < 0.50:
        return lo, hi, "1"  # оценка Adzuna, а не объявленная зарплата
    if roll < 0.52:
        return hi, lo, "0"  # перевёрнутый диапазон
    if roll < 0.53:
        return rng.choice([1, 12, 9_999_999]), None, "0"  # выброс
    return lo, hi, "0"


def build_dataset(now: datetime) -> dict[str, list[list[Version]]]:
    rng = random.Random(SEED)
    countries = list(COUNTRIES)
    dataset: dict[str, list[list[Version]]] = {c: [] for c in countries}
    for i in range(N_JOBS):
        country = rng.choices(countries, weights=[0.35, 0.25, 0.1, 0.1, 0.1, 0.1])[0]
        domain, fx, regions = COUNTRIES[country]
        area, lat, lng, _ = rng.choices(regions, weights=[r[3] for r in regions])[0]
        title, base, category = rng.choice(TITLES)
        company_base = f"{rng.choice(COMPANY_WORDS)} {rng.choice(['Analytics', 'Tech', 'Group', 'Labs', 'Digital'])}"
        company = f"{company_base} {COMPANY_FORMS[country]}"
        created = (now - timedelta(days=rng.uniform(0, DAYS))).replace(microsecond=0)
        salary_min, salary_max, predicted = _salary(rng, base * fx)
        job_id = str(4_100_000_000 + i)
        payload = {
            "__CLASS__": "Adzuna::API::Response::Job",
            "id": job_id,
            "adref": f"eyJhbGciOiJIUzI1NiJ9.mock.{i}",
            "title": title,
            "description": _description(job_id, title),
            "created": created.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "redirect_url": f"https://www.{domain}/jobs/land/ad/{job_id}?se=mock",
            "company": {
                "__CLASS__": "Adzuna::API::Response::Company",
                "display_name": company,
            },
            "location": {
                "__CLASS__": "Adzuna::API::Response::Location",
                "area": area,
                "display_name": f"{area[-1]}, {area[1]}",
            },
            "category": {
                "__CLASS__": "Adzuna::API::Response::Category",
                "tag": category,
                "label": CATEGORY_LABELS[category],
            },
            "latitude": round(lat + rng.uniform(-0.05, 0.05), 6),
            "longitude": round(lng + rng.uniform(-0.05, 0.05), 6),
        }
        if salary_min is not None:
            payload["salary_min"] = salary_min
            payload["salary_is_predicted"] = predicted
        if salary_max is not None:
            payload["salary_max"] = salary_max
        if rng.random() < 0.8:
            payload["contract_time"] = rng.choice(["full_time", "full_time", "part_time"])
        if rng.random() < 0.7:
            payload["contract_type"] = rng.choice(["permanent", "permanent", "contract"])

        versions = [Version(created, payload)]
        visible = created
        for _ in range(rng.choice([0, 0, 0, 1, 1, 2])):
            visible = visible + timedelta(hours=rng.uniform(12, 24 * 6))
            nxt = copy.deepcopy(versions[-1].payload)
            if nxt.get("salary_is_predicted") == "1":
                nxt["salary_is_predicted"] = "0"  # работодатель указал зарплату
            elif "salary_min" in nxt and nxt["salary_min"] > 1000:
                bump = rng.choice([2_000, 5_000, -2_000])
                nxt["salary_min"] += bump
                if "salary_max" in nxt:
                    nxt["salary_max"] = max(nxt["salary_min"], nxt["salary_max"] + bump)
            else:
                nxt["description"] += " Updated."
            versions.append(Version(visible, nxt))
        dataset[country].append(versions)

        # кросс-пост: та же вакансия под другим id на другом джоб-борде
        for k in range(rng.choice([0] * 22 + [1, 1, 2])):
            dup = copy.deepcopy(payload)
            dup_id = str(4_200_000_000 + i * 10 + k)
            dup["id"] = dup_id
            dup["adref"] = f"eyJhbGciOiJIUzI1NiJ9.mock.dup.{dup_id}"
            dup_created = created + timedelta(hours=rng.uniform(1, 72))
            dup["created"] = dup_created.strftime("%Y-%m-%dT%H:%M:%SZ")
            dup["redirect_url"] = f"https://www.{domain}/jobs/land/ad/{dup_id}?se=mock-board-{k}"
            dup["company"]["display_name"] = f"{company_base} {COMPANY_FORMS_ALT[country]}"
            dup["title"] = (
                title.upper()
                if country in ("gb", "us")
                else title + TITLE_SUFFIX_ALT.get(country, "")
            )
            if rng.random() < 0.5:
                for key in ("salary_min", "salary_max", "salary_is_predicted"):
                    dup.pop(key, None)
            dataset[country].append([Version(dup_created, dup)])

        # редкий брак, который должен уйти в карантин
        roll = rng.random()
        if roll < 0.004:
            payload["title"] = "   "
        elif roll < 0.007:
            payload["created"] = (now + timedelta(days=rng.randint(3, 30))).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
    return dataset


NOW = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
DATASET = build_dataset(NOW)
FAIL_RNG = random.Random()


def _decorate(payload: dict, words: list[str]) -> dict:
    """Подсветка поисковых слов и новый трекинговый токен."""
    out = copy.deepcopy(payload)
    for word in words:
        out["title"] = re.sub(
            f"({re.escape(word)})",
            r"<strong>\1</strong>",
            out["title"],
            flags=re.IGNORECASE,
        )
    out["adref"] = f"eyJhbGciOiJIUzI1NiJ9.{uuid.uuid4().hex}"
    return out


def search(country: str, page: int, params: dict[str, str]) -> tuple[int, dict]:
    if country not in DATASET:
        return 400, {
            "exception": "UNSUPPORTED_COUNTRY",
            "display": f"Unknown country: {country}",
        }
    per_page = max(1, min(int(params.get("results_per_page", 10)), 50))
    now = datetime.now(UTC)
    max_days_old = params.get("max_days_old")
    cutoff = (
        now - timedelta(days=int(max_days_old))
        if max_days_old
        else datetime.min.replace(tzinfo=UTC)
    )
    words = (params.get("what") or "").lower().split()
    excluded = (params.get("what_exclude") or "").lower().split()
    where = (params.get("where") or "").strip().lower()
    category = params.get("category")

    matched = []
    for versions in DATASET[country]:
        current = next((v for v in reversed(versions) if v.visible_from <= now), None)
        if current is None:
            continue
        p = current.payload
        created = datetime.strptime(p["created"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        if created < cutoff:
            continue
        if category and p["category"]["tag"] != category:
            continue
        text = (p["title"] + " " + p["description"]).lower()
        if words and not all(w in text for w in words):
            continue
        if excluded and any(w in text for w in excluded):
            continue
        if where and not any(where in part.lower() for part in p["location"]["area"]):
            continue
        matched.append(p)

    if params.get("sort_by") == "date":
        matched.sort(key=lambda p: (p["created"], p["id"]), reverse=True)
    chunk = [_decorate(p, words) for p in matched[(page - 1) * per_page : page * per_page]]
    salaries = [p["salary_min"] for p in matched if "salary_min" in p]
    return 200, {
        "__CLASS__": "Adzuna::API::Response::JobSearchResults",
        "count": len(matched),
        "mean": round(sum(salaries) / len(salaries), 2) if salaries else 0,
        "results": chunk,
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "mock-adzuna/1.0"

    def _send(self, code: int, body: dict, headers: dict | None = None) -> None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        url = urlparse(self.path)
        params = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/health":
            return self._send(200, {"status": "ok", "jobs": N_JOBS})
        parts = url.path.strip("/").split("/")
        if len(parts) != 6 or parts[:3] != ["v1", "api", "jobs"] or parts[4] != "search":
            return self._send(404, {"exception": "NOT_FOUND", "display": "Not found"})
        if not params.get("app_id") or not params.get("app_key"):
            return self._send(401, {"exception": "AUTH_FAIL", "display": "Authorisation failed"})

        if FAIL_RATE and FAIL_RNG.random() < FAIL_RATE:
            if FAIL_RNG.random() < 0.5:
                return self._send(503, {"exception": "SERVICE_UNAVAILABLE"})
            return self._send(
                429,
                {"exception": "RATE_LIMIT", "display": "Too many requests"},
                {"Retry-After": "1"},
            )
        try:
            code, body = search(parts[3], int(parts[5]), params)
        except ValueError as exc:
            code, body = 400, {"exception": "BAD_REQUEST", "display": str(exc)}
        return self._send(code, body)

    def log_message(self, fmt: str, *args) -> None:
        # без query string: в ней app_key
        message = (fmt % args).split("?")[0]
        log.info("%s %s", self.address_string(), message)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    log.info(
        "Мок готов: %s вакансий в %s странах, период %s дн., fail_rate=%s, порт %s",
        N_JOBS,
        len(DATASET),
        DAYS,
        FAIL_RATE,
        PORT,
    )
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
