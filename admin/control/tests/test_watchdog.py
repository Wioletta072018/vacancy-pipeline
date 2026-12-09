from __future__ import annotations

import json
import os
import threading
import time
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from django.core.management import call_command
from django.db import connection
from django.utils import timezone

from control import watchdog as wd
from control.models import PipelineSettings, RunRequest, SearchProfile


class _Server:
    """Локальный HTTP-сервер: отвечает заданным кодом и телом, запоминает POST."""

    def __init__(self):
        self.status, self.body, self.posts = 200, b"ok", []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(outer.status)
                self.end_headers()
                self.wfile.write(outer.body)

            def do_POST(self):
                length = int(self.headers["Content-Length"])
                outer.posts.append(json.loads(self.rfile.read(length)))
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()


@pytest.fixture
def server():
    srv = _Server()
    yield srv
    srv.close()


def results(**states: bool) -> list[wd.Result]:
    return [wd.Result(name, ok, "" if ok else f"{name} сломан") for name, ok in states.items()]


# Оповещения


def test_alert_only_after_threshold_and_once():
    a = wd.Alerter(fail_threshold=3, repeat_hours=6)
    assert a.update(results(dwh=False), 0) == []
    assert a.update(results(dwh=False), 60) == []
    assert a.update(results(dwh=False), 120) == ["ПРОБЛЕМА: dwh — dwh сломан"]
    assert a.update(results(dwh=False), 180) == []
    assert a.failing == ["dwh"]


def test_flapping_below_threshold_is_silent():
    a = wd.Alerter(fail_threshold=3)
    for t in range(10):
        assert a.update(results(admin=t % 2 == 0), t * 60) == []


def test_reminder_and_recovery():
    a = wd.Alerter(fail_threshold=1, repeat_hours=6)
    assert a.update(results(disk=False), 0)[0].startswith("ПРОБЛЕМА")
    assert a.update(results(disk=False), 5 * 3600) == []
    assert a.update(results(disk=False), 6 * 3600) == ["ВСЁ ЕЩЁ: disk — disk сломан"]
    assert a.update(results(disk=True), 7 * 3600) == ["ВОССТАНОВЛЕНО: disk"]
    assert a.update(results(disk=True), 8 * 3600) == []
    assert a.failing == []


def test_recovery_without_alert_is_silent():
    a = wd.Alerter(fail_threshold=3)
    a.update(results(loki=False), 0)
    assert a.update(results(loki=True), 60) == []


def test_cycle_posts_to_webhook_and_pings_heartbeat(server):
    cfg = wd.Config(http_checks={})
    a = wd.Alerter(fail_threshold=1)
    lines = wd.cycle(
        cfg,
        a,
        prefix="[srv]",
        webhook=server.url + "/hook",
        heartbeat=server.url + "/ping",
        checks=lambda _: results(dwh=False, admin=True),
    )
    assert lines == ["ПРОБЛЕМА: dwh — dwh сломан"]
    assert server.posts == [{"text": "[srv] ПРОБЛЕМА: dwh — dwh сломан"}]


def test_dead_webhook_does_not_break_cycle():
    cfg = wd.Config(http_checks={})
    lines = wd.cycle(
        cfg,
        wd.Alerter(fail_threshold=1),
        prefix="[srv]",
        webhook="http://127.0.0.1:9/hook",
        heartbeat="http://127.0.0.1:9/ping",
        checks=lambda _: results(dwh=False),
    )
    assert lines  # сообщение сформировано, ошибка доставки только в логе


# Проверки сервисов, диска, копий


def test_http_check(server):
    assert wd.check_http("x", server.url, 2).ok
    server.status = 503
    assert wd.check_http("x", server.url, 2) == wd.Result("x", False, "HTTP 503")
    down = wd.check_http("x", "http://127.0.0.1:9/", 2)
    assert not down.ok and down.detail.startswith("не отвечает")


def test_airflow_health_requires_components(server):
    healthy = {k: {"status": "healthy"} for k in wd.AIRFLOW_REQUIRED}
    server.body = json.dumps({**healthy, "triggerer": {"status": "unhealthy"}}).encode()
    assert wd.check_airflow(server.url, 2).ok  # triggerer не используется
    server.body = json.dumps({**healthy, "scheduler": {"status": "unhealthy"}}).encode()
    assert wd.check_airflow(server.url, 2) == wd.Result("airflow", False, "scheduler: unhealthy")
    server.body = b"<html>"
    assert not wd.check_airflow(server.url, 2).ok


def test_disk_thresholds(tmp_path):
    assert wd.check_disk(str(tmp_path), 0, 0).ok
    assert not wd.check_disk(str(tmp_path), 101, 0).ok
    assert not wd.check_disk(str(tmp_path / "нет"), 0, 0).ok


def test_backup_markers(tmp_path):
    cfg = wd.Config(http_checks={}, backup_dir=str(tmp_path), backup_offsite=True)
    now = time.time()
    names = {r.name: r for r in wd.check_backups(cfg, now)}
    assert not names["backup"].ok and not names["backup-offsite"].ok
    (tmp_path / ".last_verified").touch()
    (tmp_path / ".last_offsite").touch()
    assert all(r.ok for r in wd.check_backups(cfg, now))
    old = now - 27 * 3600
    os.utime(tmp_path / ".last_offsite", (old, old))
    bad = [r for r in wd.check_backups(cfg, now) if not r.ok]
    assert [r.name for r in bad] == ["backup-offsite"] and "27 ч" in bad[0].detail


def test_config_from_env(monkeypatch):
    monkeypatch.setenv("WATCHDOG_HTTP_CHECKS", "a=http://a/x  b=http://b/y\nbroken")
    monkeypatch.setenv("WATCHDOG_DISK_PATHS", "/ /backups")
    monkeypatch.setenv("BACKUP_OFFSITE", "1")
    monkeypatch.setenv("PUBLIC_DOMAIN", "Example.org.")
    cfg = wd.Config.from_env()
    assert cfg.http_checks == {"a": "http://a/x", "b": "http://b/y"}
    assert cfg.disk_paths == ("/", "/backups")
    assert cfg.backup_offsite and cfg.public_domain == "example.org"


def test_tls_check_reports_handshake_errors():
    cfg = wd.Config(http_checks={}, public_domain="example.org", tls_endpoint="127.0.0.1:9")
    result = wd.check_tls(cfg, time.time())
    assert result.name == "tls" and not result.ok and result.detail.startswith("admin.example.org")


# Данные


def _load(load_id, finished_ago, status="success"):
    now = timezone.now()
    with connection.cursor() as cursor:
        cursor.execute(
            "insert into raw.load_runs (load_id, window_start, window_end, status, started_at, "
            "finished_at) values (%s, %s, %s, %s, %s, %s)",
            [load_id, now - timedelta(days=1), now, status, now - finished_ago, now - finished_ago],
        )


def _scored(at):
    with connection.cursor() as cursor:
        cursor.execute(
            "insert into marts.fct_vacancy_scores (score_id, search_profile_id, profile_name, "
            "scoring_model_name, vacancy_id, job_title, country_code, score, rule_points, "
            "salary_points, freshness_points, rank_in_profile, is_hidden, duplicates_in_group, "
            "scored_at) values ('s1', 1, 'p', 'm', 'gb-1', 't', 'gb', 1, 1, 0, 0, 1, false, 1, %s)",
            [at],
        )


def by_name(cfg):
    return {r.name: r for r in wd.check_data(cfg, timezone.now())}


@pytest.mark.django_db
def test_data_checks_quiet_without_enabled_profiles(raw_tables, marts_tables):
    r = by_name(wd.Config(http_checks={}))
    assert r["dwh"].ok and r["queue"].ok and r["data"].ok and "marts" not in r


@pytest.mark.django_db
def test_stale_data_threshold_follows_profile_interval(raw_tables, marts_tables):
    p = SearchProfile.objects.create(name="UK", country="gb", what="de", interval_hours=1)
    SearchProfile.objects.filter(pk=p.pk).update(created_at=timezone.now() - timedelta(hours=10))
    r = by_name(wd.Config(http_checks={}))
    assert not r["data"].ok and "ни одной успешной загрузки" in r["data"].detail
    _load(1, timedelta(hours=2))
    _scored(timezone.now() - timedelta(minutes=110))
    r = by_name(wd.Config(http_checks={}))
    assert r["data"].ok and r["marts"].ok  # порог 2 × 1 ч + 1 ч
    with connection.cursor() as cursor:
        cursor.execute("update raw.load_runs set finished_at = now() - interval '4 hours'")
    r = by_name(wd.Config(http_checks={}))
    assert not r["data"].ok and "порог 3.0 ч" in r["data"].detail


@pytest.mark.django_db
def test_marts_lagging_behind_loads(raw_tables, marts_tables):
    SearchProfile.objects.create(name="UK", country="gb", what="de", interval_hours=24)
    _load(1, timedelta(hours=3))
    _scored(timezone.now() - timedelta(hours=5))  # dbt не пересобрал после загрузки
    r = by_name(wd.Config(http_checks={}))
    assert r["data"].ok and not r["marts"].ok
    with connection.cursor() as cursor:
        cursor.execute("update raw.load_runs set finished_at = now() - interval '30 minutes'")
    assert by_name(wd.Config(http_checks={}))["marts"].ok  # dbt ещё может идти


@pytest.mark.django_db
def test_scheduler_off_is_not_an_alert(raw_tables, marts_tables):
    SearchProfile.objects.create(name="UK", country="gb", what="de", interval_hours=1)
    cfg = PipelineSettings.load()
    cfg.scheduler_enabled = False
    cfg.save()
    assert by_name(wd.Config(http_checks={}))["data"].ok


@pytest.mark.django_db
def test_stuck_queue(raw_tables, marts_tables):
    rr = RunRequest.objects.create(kind="scrape", scope="all", status="queued")
    assert by_name(wd.Config(http_checks={}))["queue"].ok
    RunRequest.objects.filter(pk=rr.pk).update(requested_at=timezone.now() - timedelta(hours=2))
    r = by_name(wd.Config(http_checks={}))
    assert not r["queue"].ok and f"#{rr.pk}" in r["queue"].detail


@pytest.mark.django_db
def test_once_command_exit_code(raw_tables, marts_tables, server, monkeypatch, tmp_path):
    monkeypatch.setenv("WATCHDOG_HTTP_CHECKS", f"stub={server.url}")
    monkeypatch.setenv("WATCHDOG_AIRFLOW_HEALTH_URL", server.url)
    monkeypatch.setenv("WATCHDOG_DISK_PATHS", str(tmp_path))
    monkeypatch.setenv("WATCHDOG_DISK_MIN_FREE_PCT", "0")
    monkeypatch.setenv("WATCHDOG_DISK_MIN_FREE_GB", "0")
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path))
    server.body = json.dumps({k: {"status": "healthy"} for k in wd.AIRFLOW_REQUIRED}).encode()
    with pytest.raises(SystemExit) as exc:
        call_command("watchdog", "--once")
    assert exc.value.code == 1  # копий ещё нет
    (tmp_path / ".last_verified").touch()
    with pytest.raises(SystemExit) as exc:
        call_command("watchdog", "--once")
    assert exc.value.code == 0
