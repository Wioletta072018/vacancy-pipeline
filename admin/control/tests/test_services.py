import pytest
from django.core.exceptions import ValidationError

from control import services
from control.models import RunRequest, ScoringModel, ScoringRule, SearchProfile

pytestmark = pytest.mark.django_db(transaction=True)  # on_commit должен срабатывать


@pytest.fixture
def profile():
    return SearchProfile.objects.create(name="UK", country="gb", what="data engineer")


def test_run_is_sent_to_airflow(profile, fake_airflow):
    request = services.submit_run(profile=profile)
    request.refresh_from_db()
    assert request.status == "triggered" and request.airflow_dag_run_id.startswith("admin__")
    assert fake_airflow.triggered[0][0] == {"run_request_id": request.pk}


def test_airflow_down_keeps_request_queued(profile, fake_airflow):
    fake_airflow.down = True
    request = services.submit_run(profile=profile)
    request.refresh_from_db()
    assert request.status == "queued" and request.trigger_attempts == 1
    assert "ближайшем тике" in request.message


def test_trigger_does_not_overwrite_claimed_request(profile, fake_airflow):
    fake_airflow.down = True
    request = services.submit_run(profile=profile)
    RunRequest.objects.filter(pk=request.pk).update(status="running")  # тик уже забрал
    fake_airflow.down = False
    assert services.trigger(request.pk) is False
    request.refresh_from_db()
    assert request.status == "running"


def test_rescore_is_debounced(fake_airflow):
    fake_airflow.down = True
    assert services.queue_rescore() is not None
    assert services.queue_rescore() is None
    assert RunRequest.objects.filter(kind="rescore").count() == 1


def test_deleting_profile_cancels_pending_requests(profile, fake_airflow):
    fake_airflow.down = True
    request = services.submit_run(profile=profile)
    profile.delete()
    request.refresh_from_db()
    assert request.status == "cancelled" and request.profile is None


def test_postgres_regex_validation():
    model = ScoringModel.objects.create(name="m")
    ScoringRule(
        scoring_model=model, field="title", match_type="regex", value=r"\m(dbt)\M", points=1
    ).full_clean()
    with pytest.raises(ValidationError, match="регулярное выражение"):
        ScoringRule(
            scoring_model=model, field="title", match_type="regex", value="(", points=1
        ).full_clean()


def test_only_one_default_model():
    first = ScoringModel.objects.create(name="a", is_default=True)
    second = ScoringModel(name="b", is_default=True)
    second.full_clean()  # не падает: флаг переносится в save()
    second.save()
    first.refresh_from_db()
    assert not first.is_default and ScoringModel.objects.filter(is_default=True).count() == 1
