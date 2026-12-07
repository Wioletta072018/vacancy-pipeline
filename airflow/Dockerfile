# syntax=docker/dockerfile:1
ARG AIRFLOW_VERSION=3.4.0
ARG PYTHON_VERSION=3.12
FROM apache/airflow:${AIRFLOW_VERSION}-python${PYTHON_VERSION}

ARG AIRFLOW_VERSION
ARG PYTHON_VERSION
ENV DBT_VENV=/opt/airflow/dbt-venv \
    DBT_BIN=/opt/airflow/dbt-venv/bin/dbt \
    DBT_PROJECT_DIR=/opt/airflow/dbt

# dbt — в отдельном venv: у dbt-core и Airflow пересекающиеся зависимости,
# совместная установка рано или поздно ломает одно из двух.
COPY --chown=airflow:0 airflow/requirements-dbt.txt /tmp/requirements-dbt.txt
RUN python -m venv "${DBT_VENV}" \
    && "${DBT_VENV}/bin/pip" install --no-cache-dir -r /tmp/requirements-dbt.txt \
    && "${DBT_BIN}" --version

# Пакет загрузки — в окружение Airflow, под официальные constraints (воспроизводимая сборка)
COPY --chown=airflow:0 ingestion /tmp/ingestion
RUN pip install --no-cache-dir \
        "apache-airflow==${AIRFLOW_VERSION}" \
        /tmp/ingestion \
        --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-${PYTHON_VERSION}.txt" \
    && python -c "import vacancy_ingest, airflow.providers.postgres, airflow.providers.standard"
