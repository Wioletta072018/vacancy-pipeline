#!/usr/bin/env bash
set -euo pipefail

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  -v loader_password="$DWH_LOADER_PASSWORD" \
  -v transformer_password="$DWH_TRANSFORMER_PASSWORD" \
  -v bi_password="$DWH_BI_PASSWORD" \
  -v admin_password="$DWH_ADMIN_APP_PASSWORD" \
  -v dbname="$POSTGRES_DB" \
  -f /opt/dwh-sql/roles_and_schemas.sql
