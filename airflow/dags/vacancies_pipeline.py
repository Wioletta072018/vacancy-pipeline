from __future__ import annotations

import json
import logging
import os
import urllib.request
from datetime import UTC, datetime, timedelta

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import BaseHook, Param, dag, get_current_context, task
from airflow.sdk.exceptions import AirflowFailException
from airflow.timetables.trigger import CronTriggerTimetable

log = logging.getLogger(__name__)

DAG_ID = "vacancies_pipeline"
TICK_CRON = os.environ.get("PIPELINE_TICK_CRON", "*/15 * * * *")
DWH_CONN_ID = os.environ.get("DWH_LOADER_CONN_ID", "dwh_loader")
DBT_BIN = os.environ.get("DBT_BIN", "/opt/airflow/dbt-venv/bin/dbt")
DBT_PROJECT_DIR = os.environ.get("DBT_PROJECT_DIR", "/opt/airflow/dbt")
# dbt.log, run_results.json, manifest.json по запуску, задаче и попытке; лежат на томе
DBT_ARTIFACTS_DIR = os.environ.get("DBT_ARTIFACTS_DIR", "/opt/airflow/dbt-artifacts")
_RUN_DIR = (
    "{{ run_id | replace(':', '') | replace('+', '') }}/{{ ti.task_id }}/try_{{ ti.try_number }}"
)
ALERT_WEBHOOK_URL = os.environ.get("ALERT_WEBHOOK_URL", "")

DBT_BUILD_TASKS = ("dbt_build_staging", "dbt_build_sanitized", "dbt_build_marts")
SOFT_TASKS = ("dbt_source_freshness",)  # алерт, но не провал прогона


def notify_failure(context) -> None:
    """Лог и, если задан ALERT_WEBHOOK_URL, POST {"text": ...} (формат входящих вебхуков Slack)."""
    ti = context["task_instance"]
    text = (
        f":red_circle: {ti.dag_id}.{ti.task_id} упала (попытка {ti.try_number}), "
        f"run_id={context.get('run_id')}: {context.get('exception')}"
    )
    log.error(text)
    if not ALERT_WEBHOOK_URL.startswith(("https://", "http://")):
        return
    try:
        request = urllib.request.Request(
            ALERT_WEBHOOK_URL,
            data=json.dumps({"text": text}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(request, timeout=10)
    except Exception:  # noqa: BLE001 — сбой алерта не должен маскировать сбой задачи
        log.exception("Не удалось отправить алерт в вебхук")


def _dsn() -> str:
    import psycopg2.extensions

    conn = BaseHook.get_connection(DWH_CONN_ID)
    return psycopg2.extensions.make_dsn(
        host=conn.host,
        port=conn.port or 5432,
        dbname=conn.schema,
        user=conn.login,
        password=conn.password,
    )


def _tick_time(context) -> datetime:
    """Время по расписанию или ручного запуска: ретраи видят то же «сейчас»."""
    dag_run = context.get("dag_run")
    moment = getattr(dag_run, "run_after", None) or context.get("logical_date")
    return moment or datetime.now(UTC)


def dbt_task(task_id: str, command: str, **kwargs) -> BashOperator:
    return BashOperator(
        task_id=task_id,
        bash_command=f"{DBT_BIN} {command}",
        cwd=DBT_PROJECT_DIR,
        env={
            "DBT_PROFILES_DIR": DBT_PROJECT_DIR,
            "DBT_TARGET_PATH": f"{DBT_ARTIFACTS_DIR}/{_RUN_DIR}/target",
            "DBT_LOG_PATH": f"{DBT_ARTIFACTS_DIR}/{_RUN_DIR}/logs",
            "DBT_SEND_ANONYMOUS_USAGE_STATS": "false",
        },
        append_env=True,  # DWH_HOST, DBT_USER, DBT_PASSWORD — из окружения контейнера
        retries=1,  # только на случай сбоя соединения: упавший тест повтор не чинит
        retry_delay=timedelta(minutes=2),
        execution_timeout=timedelta(minutes=30),
        **kwargs,
    )


@dag(
    dag_id=DAG_ID,
    description="Вакансии: задания из админки → Adzuna API → raw → dbt (скоринг)",
    schedule=CronTriggerTimetable(TICK_CRON, timezone="UTC"),
    start_date=pendulum.datetime(2026, 12, 1, tz="UTC"),
    catchup=False,
    max_active_runs=1,  # загрузки и инкременты dbt не пересекаются
    is_paused_upon_creation=False,
    default_args={
        "owner": "data-team",
        "retries": 3,
        "retry_delay": timedelta(minutes=2),
        "retry_exponential_backoff": True,
        "max_retry_delay": timedelta(minutes=20),
        "on_failure_callback": notify_failure,
    },
    params={
        "run_request_id": Param(
            None,
            type=["null", "integer"],
            description="Заявка из control.run_requests; передаёт админка",
        ),
    },
    tags=["vacancies", "adzuna", "dbt", "admin"],
)
def vacancies_pipeline():
    @task(retries=2, execution_timeout=timedelta(minutes=10))
    def plan() -> dict:
        from vacancy_ingest.config import Settings
        from vacancy_ingest.runner import plan_tick

        context = get_current_context()
        conf = getattr(context.get("dag_run"), "conf", None) or {}
        own_request = context["params"].get("run_request_id") or conf.get("run_request_id")
        return plan_tick(
            Settings.from_env(),
            _dsn(),
            now=_tick_time(context),
            dag_run_id=context["run_id"],
            own_request_id=int(own_request) if own_request else None,
        )

    @task.short_circuit
    def has_work(tick_plan: dict) -> bool:
        if not tick_plan["run_dbt"]:
            log.info("Заданий, которым пора, нет; заявок нет — прогон завершён")
        return bool(tick_plan["run_dbt"])

    @task
    def jobs(tick_plan: dict) -> list[dict]:
        return tick_plan["jobs"]

    @task(
        execution_timeout=timedelta(hours=1),
        max_active_tis_per_dagrun=1,  # лимит API общий
        map_index_template="{{ profile_name }}",
    )
    def scrape_profile(job: dict) -> dict:
        from vacancy_ingest.adzuna import NonRetryableError
        from vacancy_ingest.config import Settings
        from vacancy_ingest.runner import run_job

        context = get_current_context()
        context["profile_name"] = job["profile_name"]  # для map_index_template
        try:
            return run_job(Settings.from_env(), _dsn(), job, dag_run_id=context["run_id"])
        except NonRetryableError as exc:
            raise AirflowFailException(f"{job['profile_name']}: {exc}") from exc

    @task(trigger_rule="all_done", retries=2, retry_delay=timedelta(minutes=1))
    def finalize(tick_plan: dict) -> dict:
        from airflow.sdk.execution_time.task_runner import RuntimeTaskInstance
        from vacancy_ingest.runner import finalize as finalize_requests

        context = get_current_context()
        run_id = context["run_id"]
        states = RuntimeTaskInstance.get_task_states(dag_id=DAG_ID, run_ids=[run_id]).get(
            run_id, {}
        )
        failed = sorted(
            key
            for key, state in states.items()
            if state in ("failed", "upstream_failed") and not key.startswith(SOFT_TASKS)
        )
        dbt_ok = all(states.get(name) == "success" for name in DBT_BUILD_TASKS)
        result = finalize_requests(
            _dsn(), tick_plan, dag_run_id=run_id, dbt_ok=dbt_ok, failed_tasks=failed
        )
        log.info("Итог: %s; упавшие задачи: %s", result, failed or "нет")
        if failed or not result["ok"]:
            raise AirflowFailException(
                f"Прогон с ошибками: задачи {failed or '—'}, "
                f"не загрузились задания {result['failed_profiles'] or '—'}"
            )
        return result

    tick_plan = plan()
    gate = has_work(tick_plan)
    loads = scrape_profile.expand(job=jobs(tick_plan))
    freshness = dbt_task("dbt_source_freshness", "source freshness", trigger_rule="all_done")
    staging = dbt_task(
        "dbt_build_staging", "build --selector staging_layer", trigger_rule="all_done"
    )
    sanitized = dbt_task("dbt_build_sanitized", "build --selector sanitized_layer")
    marts = dbt_task("dbt_build_marts", "build --selector marts_layer")
    done = finalize(tick_plan)

    gate >> loads
    loads >> [freshness, staging]
    staging >> sanitized >> marts >> done
    freshness >> done


vacancies_pipeline()
