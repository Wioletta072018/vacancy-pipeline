from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.contrib.admin.views.decorators import staff_member_required
from django.db import DatabaseError, connection, transaction
from django.db.models import F, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.views.decorators.cache import never_cache

from .airflow_client import AirflowUnavailable, get_client
from .models import LoadRun, PipelineSettings, RunRequest, SearchProfile

AIRFLOW_REQUIRED = ("metadatabase", "scheduler", "dag_processor")  # triggerer не используется


@never_cache
def healthz(request):
    """503 — нет БД. С ?deep=1 проверяет Airflow и DAG; их сбой — degraded с кодом 200:
    заявки копятся в очереди и выполнятся после восстановления."""
    result = {"status": "ok", "version": settings.ADMIN_VERSION, "db": "ok"}
    try:
        with connection.cursor() as cursor:
            cursor.execute("select 1")
    except DatabaseError as exc:
        result.update(status="fail", db=str(exc).splitlines()[0][:200])
        return JsonResponse(result, status=503)
    if request.GET.get("deep") == "1":
        try:
            health = get_client().health()
        except AirflowUnavailable as exc:
            result.update(status="degraded", airflow=str(exc))
        else:
            states = {k: (health.get(k) or {}).get("status") for k in AIRFLOW_REQUIRED}
            result["airflow"] = states
            if any(state != "healthy" for state in states.values()):
                result["status"] = "degraded"
            try:
                result["dag"] = get_client().dag_state()
            except AirflowUnavailable as exc:
                result["dag"] = str(exc)
            if result["dag"] != "active":
                result["status"] = "degraded"
    return JsonResponse(result)


def pipeline_status() -> dict:
    """Сводка для главной страницы и /api/status."""
    now = timezone.now()
    cfg = PipelineSettings.load()
    status = {
        "scheduler_enabled": cfg.scheduler_enabled,
        "profiles_enabled": SearchProfile.objects.filter(enabled=True).count(),
        "profiles_total": SearchProfile.objects.count(),
        "requests_active": RunRequest.objects.filter(status__in=RunRequest.ACTIVE).count(),
        "requests_failed_24h": RunRequest.objects.filter(
            status="failed", finished_at__gte=now - timedelta(hours=24)
        ).count(),
        "daily_request_budget": cfg.daily_request_budget,
        "tick_minutes": settings.SCHEDULER_TICK_MINUTES,
    }
    try:
        with transaction.atomic():  # savepoint: ошибка не ломает внешнюю транзакцию
            runs = LoadRun.objects.filter(started_at__gte=now - timedelta(hours=24))
            status["api_requests_24h"] = runs.aggregate(total=Sum("requests"))["total"] or 0
            status["loads_failed_24h"] = runs.filter(status="failed").count()
            last = (
                LoadRun.objects.filter(status="success")
                .order_by(F("finished_at").desc(nulls_last=True))
                .first()
            )
            status["last_success_at"] = last.finished_at if last else None
    except DatabaseError:  # raw.load_runs появляется с первым запуском загрузчика
        status.update(api_requests_24h=0, loads_failed_24h=0, last_success_at=None)
    return status


@never_cache
@staff_member_required
def status_api(request):
    return JsonResponse(pipeline_status())


@never_cache
@staff_member_required
def run_request_api(request, pk: int):
    rr = get_object_or_404(RunRequest, pk=pk)
    return JsonResponse(
        {
            "id": rr.pk,
            "kind": rr.kind,
            "scope": rr.scope,
            "profile_id": rr.profile_id,
            "status": rr.status,
            "message": rr.message,
            "airflow_dag_run_id": rr.airflow_dag_run_id,
            "requested_at": rr.requested_at.isoformat(),
            "finished_at": rr.finished_at.isoformat() if rr.finished_at else None,
        }
    )
