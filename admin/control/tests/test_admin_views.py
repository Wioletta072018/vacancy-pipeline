from datetime import timedelta

import pytest
from django.db import connection
from django.urls import reverse
from django.utils import timezone

from control.models import HiddenVacancy, PipelineSettings, RunRequest, ScoringModel, SearchProfile

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def model():
    return ScoringModel.objects.create(name="DE", is_default=True)


@pytest.fixture
def profile(model):
    return SearchProfile.objects.create(
        name="UK DE", country="gb", what="data engineer", interval_hours=1, scoring_model=model
    )


def test_login_required(client):
    response = client.get(reverse("admin:control_searchprofile_changelist"))
    assert response.status_code == 302 and "/login/" in response["Location"]


def test_index_shows_pipeline_status(op_client, profile):
    response = op_client.get(reverse("admin:index"))
    assert response.status_code == 200
    content = response.content.decode()
    assert "Состояние пайплайна" in content and "1 включено из 1" in content


def test_add_profile_through_admin_form(op_client, model):
    response = op_client.post(
        reverse("admin:control_searchprofile_add"),
        {
            "name": "Berlin DE",
            "enabled": "on",
            "country": "de",
            "what": "  data   engineer ",
            "what_exclude": "",
            "location": "Berlin",
            "category": "it-jobs",
            "interval_hours": "3",
            "max_pages": "5",
            "scoring_model": str(model.pk),
            "salary_target": "70000",
        },
    )
    assert response.status_code == 302, response.content.decode()[:2000]
    created = SearchProfile.objects.get(name="Berlin DE")
    assert created.what == "data engineer" and created.interval_hours == 3


def test_interval_out_of_range_is_rejected(op_client):
    response = op_client.post(
        reverse("admin:control_searchprofile_add"),
        {"name": "x", "country": "gb", "what": "data", "interval_hours": "0", "max_pages": "5"},
    )
    assert response.status_code == 200 and not SearchProfile.objects.filter(name="x").exists()


def test_changelist_without_and_with_load_history(op_client, profile, raw_tables):
    url = reverse("admin:control_searchprofile_changelist")
    assert "ещё не было" in op_client.get(url).content.decode()

    now = timezone.now()
    with connection.cursor() as cursor:
        cursor.execute(
            "insert into raw.load_runs (load_id, search_profile_id, window_start, window_end, "
            "status, started_at, finished_at, requests, inserted) "
            "values (1, %s, %s, %s, 'success', %s, %s, 3, 12)",
            [profile.pk, now - timedelta(hours=2), now - timedelta(minutes=30), now, now],
        )
    content = op_client.get(url).content.decode()
    assert "✓" in content
    # следующий запуск — через интервал после конца окна
    assert timezone.localtime(now + timedelta(minutes=30)).strftime("%H:%M") in content
    detail = op_client.get(reverse("admin:control_searchprofile_change", args=[profile.pk]))
    assert "Новых версий" in detail.content.decode()


def test_changelist_inline_edit_of_interval(op_client, profile):
    response = op_client.post(
        reverse("admin:control_searchprofile_changelist"),
        {
            "form-TOTAL_FORMS": "1",
            "form-INITIAL_FORMS": "1",
            "form-0-id": str(profile.pk),
            "form-0-enabled": "on",
            "form-0-interval_hours": "12",
            "_save": "Сохранить",
        },
    )
    assert response.status_code == 302
    profile.refresh_from_db()
    assert profile.interval_hours == 12


def test_run_now_action(op_client, profile, fake_airflow):
    response = op_client.post(
        reverse("admin:control_searchprofile_changelist"),
        {"action": "run_now", "_selected_action": [profile.pk]},
        follow=True,
    )
    request = RunRequest.objects.get()
    assert request.profile == profile and request.status == "triggered"
    assert f"Заявка #{request.pk} отправлена в Airflow" in response.content.decode()


def test_run_now_button_with_window_and_airflow_down(op_client, profile, fake_airflow):
    fake_airflow.down = True
    response = op_client.post(
        reverse("admin:control_searchprofile_run", args=[profile.pk]),
        {"lookback_hours": "48"},
        follow=True,
    )
    request = RunRequest.objects.get()
    assert request.lookback_hours == 48 and request.status == "queued"
    content = response.content.decode()
    assert f"Заявка #{request.pk} принята, но Airflow сейчас недоступен" in content
    assert 'http-equiv="refresh"' in content  # страница заявки обновляется сама


def test_add_run_request_for_all_profiles(op_client, profile, fake_airflow):
    response = op_client.post(
        reverse("admin:control_runrequest_add"), {"kind": "scrape", "scope": "all"}, follow=True
    )
    assert RunRequest.objects.get().status == "triggered"
    content = response.content.decode()
    assert "принята" in content and "Airflow сейчас недоступен" not in content
    assert "отправлена в Airflow" in content  # статус на странице заявки


def test_disable_and_delete_profile(op_client, profile):
    op_client.post(
        reverse("admin:control_searchprofile_changelist"),
        {"action": "disable", "_selected_action": [profile.pk]},
    )
    profile.refresh_from_db()
    assert not profile.enabled
    response = op_client.post(
        reverse("admin:control_searchprofile_delete", args=[profile.pk]), {"post": "yes"}
    )
    assert response.status_code == 302 and not SearchProfile.objects.exists()


def test_scoring_model_change_queues_rescore(op_client, model, fake_airflow):
    response = op_client.post(
        reverse("admin:control_scoringmodel_change", args=[model.pk]),
        {
            "name": "DE",
            "is_default": "on",
            "description": "",
            "salary_weight": "40",
            "freshness_weight": "10",
            "freshness_half_life_days": "3",
            "predicted_salary_penalty": "0",
            "rules-TOTAL_FORMS": "1",
            "rules-INITIAL_FORMS": "0",
            "rules-0-position": "1",
            "rules-0-field": "description",
            "rules-0-match_type": "regex",
            "rules-0-value": r"\m(dbt|airflow)\M",
            "rules-0-points": "15",
            "rules-0-enabled": "on",
        },
    )
    assert response.status_code == 302, response.content.decode()[:3000]
    assert model.rules.get().points == 15
    assert RunRequest.objects.get().kind == "rescore"


def test_invalid_regex_rule_shows_error(op_client, model):
    response = op_client.post(
        reverse("admin:control_scoringmodel_change", args=[model.pk]),
        {
            "name": "DE",
            "salary_weight": "30",
            "freshness_weight": "20",
            "freshness_half_life_days": "7",
            "predicted_salary_penalty": "5",
            "rules-TOTAL_FORMS": "1",
            "rules-INITIAL_FORMS": "0",
            "rules-0-position": "1",
            "rules-0-field": "title",
            "rules-0-match_type": "regex",
            "rules-0-value": "(senior",
            "rules-0-points": "5",
        },
    )
    assert response.status_code == 200
    assert "Postgres не принимает регулярное выражение" in response.content.decode()


def test_scored_vacancies_page_and_hide(op_client, profile, marts_tables, fake_airflow):
    url = reverse("admin:control_scoredvacancy_changelist")
    with connection.cursor() as cursor:
        cursor.execute(
            "insert into marts.fct_vacancy_scores (score_id, search_profile_id, profile_name, "
            "scoring_model_name, vacancy_id, job_title, country_code, score, rule_points, "
            "salary_points, freshness_points, rank_in_profile, is_hidden, duplicates_in_group) "
            "values ('s1', %s, 'UK DE', 'DE', 'gb-1', 'Senior Data Engineer', 'gb', 71.5, 35, "
            "26.5, 10, 1, false, 2)",
            [profile.pk],
        )
    content = op_client.get(url, {"profile": profile.pk}).content.decode()
    assert "Senior Data Engineer" in content and "71.50" in content and "+1 дубль" in content

    op_client.post(url, {"action": "hide", "_selected_action": ["s1"]})
    assert HiddenVacancy.objects.get().vacancy_id == "gb-1"
    assert RunRequest.objects.get().kind == "rescore"
    visible = op_client.get(url, {"hidden": "no"}).content.decode()
    assert "Senior Data Engineer" not in visible


def test_vacancy_link_only_for_http_urls(op_client, profile, marts_tables):
    with connection.cursor() as cursor:
        for i, link in enumerate(["javascript:alert(1)", "https://www.adzuna.co.uk/jobs/1"]):
            cursor.execute(
                "insert into marts.fct_vacancy_scores (score_id, search_profile_id, profile_name, "
                "scoring_model_name, vacancy_id, job_title, country_code, score, rule_points, "
                "salary_points, freshness_points, rank_in_profile, is_hidden, duplicates_in_group, "
                "vacancy_url) "
                "values (%s, %s, 'p', 'm', %s, %s, 'gb', 1, 0, 0, 1, %s, false, 1, %s)",
                [f"s{i}", profile.pk, f"gb-{i}", f"Job {i}", i + 1, link],
            )
    content = op_client.get(reverse("admin:control_scoredvacancy_changelist")).content.decode()
    assert "javascript:" not in content
    assert 'href="https://www.adzuna.co.uk/jobs/1"' in content


def test_run_now_rejects_too_long_window(op_client, profile, fake_airflow):
    url = reverse("admin:control_searchprofile_run", args=[profile.pk])
    response = op_client.post(url, {"lookback_hours": "100000"}, follow=True)
    assert "Окно не больше 720 часов" in response.content.decode()
    assert not RunRequest.objects.exists()


def test_yaml_upload_size_is_limited(op_client):
    from django.core.files.uploadedfile import SimpleUploadedFile

    big = SimpleUploadedFile("big.yaml", b"#" * (1024 * 1024 + 1))
    response = op_client.post(
        reverse("admin:control_config_import"), {"config": big, "dry_run": "on"}
    )
    assert "Файл больше 1 МБ" in response.content.decode()


def test_scored_vacancies_before_first_dbt_run(op_client):
    response = op_client.get(reverse("admin:control_scoredvacancy_changelist"))
    assert response.status_code == 302  # мягкий редирект с подсказкой, а не 500


def test_settings_singleton_and_yaml(op_client, config_text):
    response = op_client.get(reverse("admin:control_pipelinesettings_changelist"))
    assert response.status_code == 302
    op_client.post(
        reverse("admin:control_pipelinesettings_change", args=[1]),
        {
            "scheduler_enabled": "",
            "daily_request_budget": "100",
            "max_requests_per_run": "20",
            "initial_lookback_days": "3",
            "overlap_minutes": "30",
        },
    )
    settings = PipelineSettings.load()
    assert not settings.scheduler_enabled and settings.daily_request_budget == 100

    from django.core.files.uploadedfile import SimpleUploadedFile

    upload = SimpleUploadedFile("p.yaml", config_text.encode(), content_type="application/x-yaml")
    response = op_client.post(reverse("admin:control_config_import"), {"config": upload})
    assert "добавлено 6" in response.content.decode()
    assert SearchProfile.objects.count() == 4
    exported = op_client.get(reverse("admin:control_config_export"))
    assert exported["Content-Disposition"].startswith("attachment")
    assert "Data Engineer — Великобритания" in exported.content.decode()


def test_viewer_group_cannot_run(client, django_user_model, profile):
    from django.contrib.auth.models import Group

    viewer = django_user_model.objects.create_user("v", password="pass-12345", is_staff=True)
    viewer.groups.add(Group.objects.get(name="Наблюдатели"))
    client.force_login(viewer)
    page = client.get(reverse("admin:control_searchprofile_changelist")).content.decode()
    assert "UK DE" in page and "run_now" not in page


def test_health_and_api(op_client, fake_airflow, profile):
    from django.test import Client

    client = Client()  # аноним
    assert client.get("/healthz").json()["status"] == "ok"
    deep_ok = client.get("/healthz?deep=1").json()
    assert deep_ok["status"] == "ok" and deep_ok["dag"] == "active"
    fake_airflow.dag = "paused"  # DAG на паузе — админка честно сообщает
    assert client.get("/healthz?deep=1").json()["status"] == "degraded"
    fake_airflow.dag = "active"
    fake_airflow.down = True
    deep = client.get("/healthz?deep=1")
    assert deep.status_code == 200 and deep.json()["status"] == "degraded"
    assert client.get("/api/status").status_code == 302  # только для персонала
    status = op_client.get("/api/status").json()
    assert status["profiles_enabled"] == 1
    request = RunRequest.objects.create(kind="rescore", scope="all")
    assert op_client.get(f"/api/run-requests/{request.pk}").json()["status"] == "queued"


def test_next_run_respects_failure_cooldown(op_client, profile, raw_tables):
    """Как у планировщика: после ошибки — пауза min(интервал, 1 ч), а не «сейчас»."""
    now = timezone.now()
    with connection.cursor() as cursor:
        cursor.execute(
            "insert into raw.load_runs (load_id, search_profile_id, window_start, window_end, "
            "status, started_at, finished_at) values "
            "(1, %s, %s, %s, 'success', %s, %s), (2, %s, %s, %s, 'failed', %s, %s)",
            [
                profile.pk,
                now - timedelta(hours=5),
                now - timedelta(hours=3),
                now - timedelta(hours=3),
                now - timedelta(hours=3),
                profile.pk,
                now - timedelta(hours=3),
                now - timedelta(minutes=10),
                now - timedelta(minutes=10),
                now - timedelta(minutes=10),
            ],
        )
    content = op_client.get(reverse("admin:control_searchprofile_changelist")).content.decode()
    expected = timezone.localtime(now + timedelta(minutes=50)).strftime("%H:%M")
    assert "≈ " in content and expected in content


def test_import_and_unhide_need_matching_permissions(client, django_user_model, profile):
    from django.contrib.auth.models import Permission

    user = django_user_model.objects.create_user("limited", password="pass-12345", is_staff=True)
    user.user_permissions.set(
        Permission.objects.filter(
            codename__in=[
                "change_searchprofile",
                "change_scoringmodel",
                "view_scoredvacancy",
                "add_hiddenvacancy",
            ]
        )
    )
    client.force_login(user)
    # только change — мало: импорт ещё и добавляет задания и модели
    response = client.get(reverse("admin:control_config_import"))
    assert response.status_code == 302
    from django.contrib import admin as dj_admin

    from control.admin import ScoredVacancyAdmin
    from control.models import ScoredVacancy

    model_admin = ScoredVacancyAdmin(ScoredVacancy, dj_admin.site)
    request = type("R", (), {"user": user})()
    assert model_admin.has_hide_permission(request)
    assert not model_admin.has_unhide_permission(request)  # вернуть = удалить из скрытых


def test_status_before_first_load_keeps_transaction_usable(profile):
    """До первого прогона загрузчика raw.load_runs нет: сводка не падает и не ломает транзакцию."""
    from django.db import transaction

    from control.views import pipeline_status

    with transaction.atomic():  # как при ATOMIC_REQUESTS или вызове из сервисного кода
        status = pipeline_status()
        assert status["api_requests_24h"] == 0 and status["last_success_at"] is None
        # без savepoint внутри pipeline_status: «current transaction is aborted»
        assert SearchProfile.objects.count() == 1
