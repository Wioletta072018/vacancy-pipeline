from __future__ import annotations

import json
import logging
import os
import socket
import ssl
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from django.db import DatabaseError
from django.db.models import F, Max, Min
from django.utils import timezone

log = logging.getLogger("watchdog")

AIRFLOW_REQUIRED = ("metadatabase", "scheduler", "dag_processor")
DEFAULT_HTTP_CHECKS = (
    "admin=http://admin:8000/healthz "
    "metabase=http://metabase:3000/api/health "
    "grafana=http://grafana:3000/api/health "
    "loki=http://loki:3100/ready "
    "alloy=http://alloy:12345/-/ready"
)


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _env_float(name: str, default: float) -> float:
    value = _env(name)
    return float(value) if value else default


@dataclass(frozen=True)
class Result:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class Config:
    http_checks: dict[str, str]
    airflow_health_url: str = "http://airflow-apiserver:8080/api/v2/monitor/health"
    disk_paths: tuple[str, ...] = ("/backups",)
    disk_min_free_pct: float = 15.0
    disk_min_free_gb: float = 5.0
    max_data_age_hours: float = 0.0  # 0 — 2 × самый частый интервал заданий + 1 ч
    marts_lag_hours: float = 2.0
    queue_max_minutes: float = 60.0
    backup_dir: str = "/backups"
    backup_interval_hours: float = 24.0
    backup_offsite: bool = False
    public_domain: str = ""
    tls_endpoint: str = "caddy:443"
    tls_min_days: float = 14.0
    timeout: float = 5.0

    @classmethod
    def from_env(cls) -> Config:
        checks = {}
        for item in _env("WATCHDOG_HTTP_CHECKS", DEFAULT_HTTP_CHECKS).split():
            name, sep, url = item.partition("=")
            if sep and url:
                checks[name] = url
        return cls(
            http_checks=checks,
            airflow_health_url=_env("WATCHDOG_AIRFLOW_HEALTH_URL", cls.airflow_health_url),
            disk_paths=tuple(_env("WATCHDOG_DISK_PATHS", "/backups").split()),
            disk_min_free_pct=_env_float("WATCHDOG_DISK_MIN_FREE_PCT", 15),
            disk_min_free_gb=_env_float("WATCHDOG_DISK_MIN_FREE_GB", 5),
            max_data_age_hours=_env_float("WATCHDOG_MAX_DATA_AGE_HOURS", 0),
            marts_lag_hours=_env_float("WATCHDOG_MARTS_LAG_HOURS", 2),
            queue_max_minutes=_env_float("WATCHDOG_QUEUE_MAX_MINUTES", 60),
            backup_dir=_env("BACKUP_DIR", "/backups"),
            backup_interval_hours=_env_float("BACKUP_INTERVAL_HOURS", 24),
            backup_offsite=bool(_env("BACKUP_OFFSITE")),
            public_domain=_env("PUBLIC_DOMAIN").lower().rstrip("."),
            tls_endpoint=_env("WATCHDOG_TLS_ENDPOINT", "caddy:443"),
            tls_min_days=_env_float("WATCHDOG_TLS_MIN_DAYS", 14),
        )


def _get(url: str, timeout: float) -> tuple[int, bytes]:
    request = urllib.request.Request(url, headers={"User-Agent": "vacancies-watchdog"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return response.status, response.read(65536)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(65536)


def _short(exc: Exception) -> str:
    reason = getattr(exc, "reason", None)
    return str(reason or exc).splitlines()[0][:160]


def check_http(name: str, url: str, timeout: float) -> Result:
    try:
        status, _ = _get(url, timeout)
    except (OSError, ValueError) as exc:
        return Result(name, False, f"не отвечает: {_short(exc)}")
    if 200 <= status < 300:
        return Result(name, True)
    return Result(name, False, f"HTTP {status}")


def check_airflow(url: str, timeout: float) -> Result:
    try:
        status, body = _get(url, timeout)
        health = json.loads(body)
    except (OSError, ValueError) as exc:
        return Result("airflow", False, f"не отвечает: {_short(exc)}")
    if status != 200 or not isinstance(health, dict):
        return Result("airflow", False, f"HTTP {status}")
    bad = [
        f"{part}: {(health.get(part) or {}).get('status') or 'нет данных'}"
        for part in AIRFLOW_REQUIRED
        if (health.get(part) or {}).get("status") != "healthy"
    ]
    return Result("airflow", not bad, ", ".join(bad))


def check_disk(path: str, min_free_pct: float, min_free_gb: float) -> Result:
    name = f"disk:{path}"
    try:
        st = os.statvfs(path)
    except OSError as exc:
        return Result(name, False, f"не прочитать: {_short(exc)}")
    total = st.f_blocks * st.f_frsize
    free = st.f_bavail * st.f_frsize
    pct = 100.0 * free / total if total else 0.0
    detail = f"свободно {free / 2**30:.1f} ГБ ({pct:.0f}%)"
    return Result(name, pct >= min_free_pct and free >= min_free_gb * 2**30, detail)


def _hours(td: timedelta) -> str:
    h = td.total_seconds() / 3600
    return f"{h:.1f} ч" if h < 48 else f"{h / 24:.1f} дн."


def check_data(cfg: Config, now: datetime) -> list[Result]:
    """Свежесть raw (успешные загрузки), витрин (скоринг пересобран после загрузки), очередь."""
    from .models import LoadRun, PipelineSettings, RunRequest, ScoredVacancy, SearchProfile

    results = []
    try:
        settings = PipelineSettings.load()
        profiles = SearchProfile.objects.filter(enabled=True)
        agg = profiles.aggregate(interval=Min("interval_hours"), first=Min("created_at"))
        stuck = (
            RunRequest.objects.filter(status__in=("queued", "triggered"))
            .order_by("requested_at")
            .first()
        )
    except DatabaseError as exc:
        return [Result("dwh", False, f"нет связи с DWH: {_short(exc)}")]
    results.append(Result("dwh", True))

    if stuck and now - stuck.requested_at > timedelta(minutes=cfg.queue_max_minutes):
        results.append(
            Result(
                "queue",
                False,
                f"заявка #{stuck.pk} ждёт Airflow {_hours(now - stuck.requested_at)}",
            )
        )
    else:
        results.append(Result("queue", True))

    if not settings.scheduler_enabled or agg["interval"] is None:
        results.append(Result("data", True, "планировщик выключен или нет включённых заданий"))
        return results
    limit = timedelta(hours=cfg.max_data_age_hours or 2 * agg["interval"] + 1)
    try:
        last = (
            LoadRun.objects.filter(status="success")
            .order_by(F("finished_at").desc(nulls_last=True))
            .first()
        )
    except DatabaseError:
        last = None  # raw.load_runs появляется с первым запуском загрузчика
    since = last.finished_at if last and last.finished_at else agg["first"]
    if now - since > limit:
        what = "успешной загрузки" if last else "ни одной успешной загрузки с создания задания"
        results.append(
            Result("data", False, f"нет {what} {_hours(now - since)} (порог {_hours(limit)})")
        )
    else:
        results.append(Result("data", True))

    if last and last.finished_at:
        lag = timedelta(hours=cfg.marts_lag_hours)
        try:
            scored_at = ScoredVacancy.objects.aggregate(at=Max("scored_at"))["at"]
        except DatabaseError:
            scored_at = None
        stale = scored_at is None or scored_at < last.finished_at
        if stale and now - last.finished_at > lag:
            results.append(
                Result(
                    "marts",
                    False,
                    "витрины не пересобраны после загрузки "
                    f"{_hours(now - last.finished_at)} назад (dbt?)",
                )
            )
        else:
            results.append(Result("marts", True))
    return results


def check_backups(cfg: Config, now_ts: float) -> list[Result]:
    limit = (cfg.backup_interval_hours + 2) * 3600
    markers = [("backup", ".last_verified", "проверенного набора копий")]
    if cfg.backup_offsite:
        markers.append(("backup-offsite", ".last_offsite", "выгрузки копий в S3"))
    results = []
    for name, marker, what in markers:
        path = Path(cfg.backup_dir) / marker
        try:
            age = now_ts - path.stat().st_mtime
        except OSError:
            results.append(Result(name, False, f"нет {what}"))
            continue
        ok = age <= limit
        results.append(Result(name, ok, "" if ok else f"нет {what} {age / 3600:.0f} ч"))
    return results


def check_tls(cfg: Config, now_ts: float) -> Result:
    """Сертификат admin.<домен>, как его отдаёт Caddy изнутри сети: без зависимости от NAT."""
    host = f"admin.{cfg.public_domain}"
    endpoint, _, port = cfg.tls_endpoint.rpartition(":")
    context = ssl.create_default_context()
    try:
        with (
            socket.create_connection((endpoint, int(port)), timeout=cfg.timeout) as sock,
            context.wrap_socket(sock, server_hostname=host) as tls,
        ):
            cert = tls.getpeercert()
    except (OSError, ValueError) as exc:
        return Result("tls", False, f"{host}: {_short(exc)}")
    days = (ssl.cert_time_to_seconds(cert["notAfter"]) - now_ts) / 86400
    ok = days >= cfg.tls_min_days
    return Result("tls", ok, f"{host}: сертификат истекает через {days:.0f} дн.")


def run_checks(cfg: Config) -> list[Result]:
    now, now_ts = timezone.now(), time.time()
    results = [check_http(name, url, cfg.timeout) for name, url in cfg.http_checks.items()]
    results.append(check_airflow(cfg.airflow_health_url, cfg.timeout))
    results += [check_disk(p, cfg.disk_min_free_pct, cfg.disk_min_free_gb) for p in cfg.disk_paths]
    results += check_data(cfg, now)
    results += check_backups(cfg, now_ts)
    if cfg.public_domain:
        results.append(check_tls(cfg, now_ts))
    return results


@dataclass
class _State:
    failures: int = 0
    alerted_at: float | None = None
    detail: str = ""


@dataclass
class Alerter:
    """Решает, о чём сообщать: порог неудач подряд, напоминания, восстановление."""

    fail_threshold: int = 3
    repeat_hours: float = 6.0
    states: dict[str, _State] = field(default_factory=dict)

    def update(self, results: Iterable[Result], now_ts: float) -> list[str]:
        new, still, recovered = [], [], []
        for r in results:
            st = self.states.setdefault(r.name, _State())
            if r.ok:
                if st.alerted_at is not None:
                    recovered.append(r.name)
                self.states[r.name] = _State()
                continue
            st.failures += 1
            st.detail = r.detail
            if st.failures < self.fail_threshold:
                continue
            if st.alerted_at is None:
                st.alerted_at = now_ts
                new.append(f"{r.name} — {r.detail}")
            elif now_ts - st.alerted_at >= self.repeat_hours * 3600:
                st.alerted_at = now_ts
                still.append(f"{r.name} — {r.detail}")
        lines = []
        if new:
            lines.append("ПРОБЛЕМА: " + "; ".join(new))
        if still:
            lines.append("ВСЁ ЕЩЁ: " + "; ".join(still))
        if recovered:
            lines.append("ВОССТАНОВЛЕНО: " + ", ".join(recovered))
        return lines

    @property
    def failing(self) -> list[str]:
        return sorted(n for n, st in self.states.items() if st.alerted_at is not None)


def post_webhook(url: str, text: str, timeout: float = 10) -> bool:
    if not url.startswith(("https://", "http://")):
        return False
    request = urllib.request.Request(
        url,
        data=json.dumps({"text": text}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout):  # noqa: S310
            return True
    except (OSError, ValueError) as exc:
        log.warning("вебхук не принял оповещение: %s", _short(exc))
        return False


def ping(url: str, timeout: float = 10) -> None:
    if not url.startswith(("https://", "http://")):
        return
    try:
        _get(url, timeout)
    except (OSError, ValueError) as exc:
        log.warning("heartbeat не отправлен: %s", _short(exc))


def cycle(
    cfg: Config,
    alerter: Alerter,
    *,
    prefix: str,
    webhook: str,
    heartbeat: str,
    checks: Callable[[Config], list[Result]] = run_checks,
) -> list[str]:
    results = checks(cfg)
    for r in results:
        if not r.ok:
            log.info("проверка %s: %s", r.name, r.detail)
    lines = alerter.update(results, time.time())
    for line in lines:
        log.warning("%s %s", prefix, line)
    if lines and webhook:
        post_webhook(webhook, "\n".join(f"{prefix} {line}" for line in lines))
    ping(heartbeat)
    return lines
