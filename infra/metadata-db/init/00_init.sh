#!/usr/bin/env bash
set -euo pipefail

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  -v airflow_password="$AIRFLOW_DB_PASSWORD" \
  -v metabase_password="$METABASE_DB_PASSWORD" <<'SQL'
select format('create role %I login', r)
from unnest(array['airflow', 'metabase']) as r
where not exists (select 1 from pg_roles where rolname = r)
\gexec

alter role airflow  password :'airflow_password';
alter role metabase password :'metabase_password';

select 'create database airflow owner airflow'
where not exists (select 1 from pg_database where datname = 'airflow')
\gexec

select 'create database metabase owner metabase'
where not exists (select 1 from pg_database where datname = 'metabase')
\gexec
SQL
