from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pendulum
import pytest

DAGS_DIR = Path(__file__).resolve().parents[1] / "dags"
DBT_TASKS = (
    "dbt_source_freshness",
    "dbt_build_staging",
    "dbt_build_sanitized",
    "dbt_build_marts",
)


@pytest.fixture(scope="module")
def dagbag():
    from airflow.dag_processing.dagbag import DagBag

    return DagBag(dag_folder=str(DAGS_DIR))


@pytest.fixture(scope="module")
def dag(dagbag):
    return dagbag.dags["vacancies_pipeline"]  # без обращения к метаБД


def _downstream(dag, task_id):
    return dag.get_task(task_id).downstream_task_ids


def test_no_import_errors(dagbag):
    assert dagbag.import_errors == {}


def test_graph(dag):
    assert set(dag.task_ids) == {
        "plan",
        "has_work",
        "jobs",
        "scrape_profile",
        *DBT_TASKS,
        "finalize",
    }
    assert _downstream(dag, "plan") == {"has_work", "jobs", "finalize"}
    assert _downstream(dag, "has_work") == {"scrape_profile"}
    assert _downstream(dag, "scrape_profile") == {
        "dbt_source_freshness",
        "dbt_build_staging",
    }
    assert _downstream(dag, "dbt_build_staging") == {"dbt_build_sanitized"}
    assert _downstream(dag, "dbt_build_sanitized") == {"dbt_build_marts"}
    assert _downstream(dag, "dbt_build_marts") == {"finalize"}
    assert _downstream(dag, "dbt_source_freshness") == {"finalize"}


def test_failed_profile_does_not_block_marts_and_finalize_always_runs(dag):
    """Падение одного задания не мешает построить витрины на остальных данных,
    а итог по заявкам из админки записывается при любом исходе."""
    assert dag.get_task("dbt_build_staging").trigger_rule == "all_done"
    assert dag.get_task("dbt_source_freshness").trigger_rule == "all_done"
    assert dag.get_task("finalize").trigger_rule == "all_done"


def test_scrape_is_mapped_per_profile_and_serialized(dag):
    scrape = dag.get_task("scrape_profile")
    assert scrape.max_active_tis_per_dagrun == 1  # общий лимит API
    assert scrape.retries == 3
    assert scrape.retry_exponential_backoff
    assert scrape.execution_timeout == timedelta(hours=1)


def test_retries_configured(dag):
    for task_id in DBT_TASKS:
        assert dag.get_task(task_id).retries == 1
    assert dag.get_task("plan").retries == 2
    assert dag.get_task("finalize").retries == 2


def test_tick_every_15_minutes(dag):
    # catchup=False считает от max(earliest, сейчас), поэтому дата заведомо в будущем
    after = pendulum.datetime(2100, 1, 4, 10, 7, tz="UTC")
    info = dag.timetable.next_dagrun_info(
        last_automated_data_interval=None, restriction=_restriction(after)
    )
    assert info is not None
    assert info.run_after == pendulum.datetime(2100, 1, 4, 10, 15, tz="UTC")


def test_single_active_run_and_admin_param(dag):
    assert dag.max_active_runs == 1
    assert dag.catchup is False
    assert "run_request_id" in dag.params


def _restriction(earliest):
    from airflow.timetables.base import TimeRestriction

    return TimeRestriction(earliest=earliest, latest=None, catchup=False)


def test_dbt_artifacts_are_persisted_per_run(dag):
    """Логи и артефакты dbt пишутся на том, в каталог конкретного запуска и попытки."""
    for task_id in DBT_TASKS:
        env = dag.get_task(task_id).env
        for key in ("DBT_TARGET_PATH", "DBT_LOG_PATH"):
            assert env[key].startswith("/opt/airflow/dbt-artifacts/")
            assert "{{ run_id" in env[key] and "ti.try_number" in env[key]
        assert "env" in dag.get_task(task_id).template_fields


def test_maintenance_dag_cleans_logs_and_artifacts(dagbag):
    maintenance = dagbag.dags["maintenance_log_cleanup"]
    assert set(maintenance.task_ids) == {
        "cleanup_airflow_logs",
        "cleanup_dbt_artifacts",
    }
    for task in maintenance.tasks:
        assert "-mindepth 1" in task.bash_command  # корень тома не удаляется
        assert "-mtime +30" in task.bash_command


def test_sanitized_layer_runs_between_staging_and_marts(dag):
    """Санитайз-зона — отдельный шаг: отбраковку и дедупликацию видно в логах своей задачи."""
    task = dag.get_task("dbt_build_sanitized")
    assert "--selector sanitized_layer" in task.bash_command
    assert task.upstream_task_ids == {"dbt_build_staging"}
    assert task.downstream_task_ids == {"dbt_build_marts"}
