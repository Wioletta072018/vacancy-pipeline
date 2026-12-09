import pytest
from django.core.management import CommandError, call_command

from control.models import RunRequest, SearchProfile


@pytest.fixture
def profiles(db):
    return [
        SearchProfile.objects.create(name="UK DE", country="gb", what="data engineer"),
        SearchProfile.objects.create(name="Berlin", country="de", what="data", enabled=False),
    ]


def test_all_enabled_profiles(profiles, fake_airflow, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):  # отправка в Airflow — после коммита
        call_command("run_now")
    request = RunRequest.objects.get()
    assert request.scope == "all" and request.status == "triggered"
    assert fake_airflow.triggered[0][0] == {"run_request_id": request.pk}


def test_one_profile_by_name_or_id_with_window(profiles, fake_airflow):
    call_command("run_now", "--profile", "UK DE", "--hours", "48")
    call_command("run_now", "--profile", str(profiles[1].pk))
    first, second = RunRequest.objects.order_by("pk")
    assert (first.profile, first.lookback_hours) == (profiles[0], 48)
    assert second.profile == profiles[1]


def test_airflow_down_leaves_request_queued(profiles, fake_airflow):
    fake_airflow.down = True
    call_command("run_now")
    assert RunRequest.objects.get().status == "queued"  # заберёт тик расписания


@pytest.mark.parametrize(
    "args, error",
    [
        (["--profile", "нет такого"], "Нет задания"),
        (["--hours", "0"], "--hours"),
        (["--hours", "721"], "--hours"),
    ],
)
def test_bad_arguments(profiles, args, error):
    with pytest.raises(CommandError, match=error):
        call_command("run_now", *args)


def test_no_enabled_profiles(db):
    with pytest.raises(CommandError, match="Нет включённых заданий"):
        call_command("run_now")


def test_wait_reports_failure_and_timeout(profiles, fake_airflow, monkeypatch):
    monkeypatch.setattr("control.management.commands.run_now.time.sleep", lambda _: None)
    original = RunRequest.refresh_from_db

    def finish_as_failed(self, *args, **kwargs):
        original(self, *args, **kwargs)
        if self.status in RunRequest.ACTIVE:
            RunRequest.objects.filter(pk=self.pk).update(status="failed", message="HTTP 400")
            original(self, *args, **kwargs)

    monkeypatch.setattr(RunRequest, "refresh_from_db", finish_as_failed)
    with pytest.raises(CommandError, match="ошибка. HTTP 400"):
        call_command("run_now", "--wait", "60")

    monkeypatch.setattr(RunRequest, "refresh_from_db", original)
    with pytest.raises(CommandError, match="ещё в очереди"):
        call_command("run_now", "--wait", "1")


def test_wait_success(profiles, fake_airflow, monkeypatch, capsys):
    monkeypatch.setattr("control.management.commands.run_now.time.sleep", lambda _: None)
    original = RunRequest.refresh_from_db
    calls = {"n": 0}

    def progress(self, *args, **kwargs):
        original(self, *args, **kwargs)
        calls["n"] += 1
        if calls["n"] == 2:
            RunRequest.objects.filter(pk=self.pk).update(status="success", message="загружено 50")
            original(self, *args, **kwargs)

    monkeypatch.setattr(RunRequest, "refresh_from_db", progress)
    call_command("run_now", "--wait", "60")
    assert "выполнена. загружено 50" in capsys.readouterr().out
