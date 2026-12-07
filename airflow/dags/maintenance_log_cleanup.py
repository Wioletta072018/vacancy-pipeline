from __future__ import annotations

import os
from datetime import timedelta

import pendulum
from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import dag

RETENTION_DAYS = int(os.environ.get("LOG_RETENTION_DAYS", "30"))
AIRFLOW_LOGS_DIR = os.environ.get("AIRFLOW_LOGS_DIR", "/opt/airflow/logs")
DBT_ARTIFACTS_DIR = os.environ.get("DBT_ARTIFACTS_DIR", "/opt/airflow/dbt-artifacts")


@dag(
    dag_id="maintenance_log_cleanup",
    description="Удаление логов Airflow и артефактов dbt старше LOG_RETENTION_DAYS",
    schedule="30 4 * * *",
    start_date=pendulum.datetime(2026, 11, 1, tz="UTC"),
    catchup=False,
    max_active_runs=1,
    is_paused_upon_creation=False,
    default_args={
        "owner": "data-team",
        "retries": 1,
        "retry_delay": timedelta(minutes=10),
    },
    tags=["maintenance"],
)
def maintenance_log_cleanup():
    # -mindepth 1: корневые каталоги томов не удаляются
    BashOperator(
        task_id="cleanup_airflow_logs",
        bash_command=(
            "set -euo pipefail; "
            f'find "{AIRFLOW_LOGS_DIR}" -mindepth 1 -type f -name "*.log*" '
            f"-mtime +{RETENTION_DAYS} -print -delete | wc -l | xargs echo 'Удалено файлов:'; "
            f'find "{AIRFLOW_LOGS_DIR}" -mindepth 1 -type d -empty -delete'
        ),
    )
    BashOperator(
        task_id="cleanup_dbt_artifacts",
        bash_command=(
            "set -euo pipefail; "
            f'mkdir -p "{DBT_ARTIFACTS_DIR}"; '
            f'find "{DBT_ARTIFACTS_DIR}" -mindepth 1 -maxdepth 1 -type d '
            f"-mtime +{RETENTION_DAYS} -print -exec rm -rf {{}} + | wc -l | xargs echo 'Удалено запусков:'"
        ),
    )


maintenance_log_cleanup()
