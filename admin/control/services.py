from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone

from .airflow_client import AirflowUnavailable, get_client
from .models import HiddenVacancy, RunRequest, SearchProfile

log = logging.getLogger(__name__)


def submit_run(
    *,
    kind: str = "scrape",
    scope: str = "profile",
    profile: SearchProfile | None = None,
    lookback_hours: int | None = None,
    user=None,
) -> RunRequest:
    """Создаёт заявку и после коммита отправляет её в Airflow."""
    request = RunRequest.objects.create(
        kind=kind,
        scope=scope,
        profile=profile,
        profile_name=profile.name if profile else "",
        lookback_hours=lookback_hours,
        requested_by=user if getattr(user, "is_authenticated", False) else None,
    )
    transaction.on_commit(lambda: trigger(request.pk))
    return request


def trigger(request_id: int) -> bool:
    """False — заявка не отправлена и ждёт тика расписания."""
    request = RunRequest.objects.filter(pk=request_id).first()
    if request is None or request.status != "queued":
        return False
    run_id = f"admin__{request.pk}__{timezone.now():%Y%m%dT%H%M%S}"
    try:
        dag_run_id = get_client().trigger({"run_request_id": request.pk}, run_id)
    except AirflowUnavailable as exc:
        RunRequest.objects.filter(pk=request.pk, status="queued").update(
            trigger_attempts=request.trigger_attempts + 1,
            message=f"Airflow недоступен ({exc}). Заявка выполнится на ближайшем тике расписания.",
        )
        log.warning("Заявка #%s не отправлена в Airflow: %s", request.pk, exc)
        return False
    # условный UPDATE: заявку мог уже забрать тик расписания
    RunRequest.objects.filter(pk=request.pk, status="queued").update(
        status="triggered",
        triggered_at=timezone.now(),
        airflow_dag_run_id=dag_run_id,
        trigger_attempts=request.trigger_attempts + 1,
        message="",
    )
    log.info("Заявка #%s отправлена в Airflow: %s", request.pk, dag_run_id)
    return True


def queue_rescore(user=None) -> RunRequest | None:
    """Новая заявка не создаётся, если пересчёт уже ждёт: он подхватит изменения."""
    pending = RunRequest.objects.filter(kind="rescore", status__in=("queued", "triggered"))
    if pending.exists():
        return None
    return submit_run(kind="rescore", scope="all", user=user)


def cancel(request: RunRequest) -> bool:
    updated = RunRequest.objects.filter(pk=request.pk, status__in=("queued", "triggered")).update(
        status="cancelled", finished_at=timezone.now(), message="отменена оператором"
    )
    return bool(updated)


def hide_vacancies(items: list[tuple[str, str]], user=None, reason: str = "") -> int:
    created = 0
    for vacancy_id, title in items:
        _, was_created = HiddenVacancy.objects.get_or_create(
            vacancy_id=vacancy_id,
            defaults={"job_title": title[:300], "hidden_by": user, "reason": reason},
        )
        created += was_created
    return created
