#!/usr/bin/env bash
set -euo pipefail

stamp="${1:?набор: latest или метка вида 20261202T030000Z}"
from="${2:-}"
WRITERS=(airflow-scheduler airflow-dag-processor airflow-apiserver admin metabase)

c() { docker compose "$@"; }
log() { echo "$(date -u +%FT%TZ) restore: $*"; }

if [[ "$from" == "--from-s3" ]]; then
  stamp=$(c exec -T backup-offsite bash /scripts/fetch.sh "$stamp" | tail -n 1)
elif [[ "$stamp" == "latest" ]]; then
  stamp=$(c exec -T backup cat /backups/.last_stamp)
fi
[[ "$stamp" =~ ^[0-9]{8}T[0-9]{6}Z$ ]] || { log "не понял метку набора: «$stamp»"; exit 1; }
c exec -T backup test -f "/backups/dwh-$stamp.dump" || { log "нет копии DWH dwh-$stamp.dump"; exit 1; }

files=("dwh-$stamp.dump")
for db in airflow metabase; do
  if c exec -T backup test -f "/backups/$db-$stamp.dump"; then
    files+=("$db-$stamp.dump")
  else
    log "в наборе нет копии $db — эта БД останется как есть"
  fi
done

log "набор $stamp (${files[*]}): останавливаю ${WRITERS[*]}"
c stop "${WRITERS[@]}"
trap 'log "ОШИБКА — сервисы остановлены; после разбора: docker compose up -d"' ERR
for f in "${files[@]}"; do
  c exec -T backup bash /scripts/restore.sh "$f"
done

log "миграции: копия могла быть сделана предыдущей версией"
c run --rm airflow-init
c run --rm airflow-bootstrap
c run --rm admin-init
c up -d
scripts/wait-for-stack.sh "${WAIT_TIMEOUT:-900}"
log "пересборка витрин"
c exec -T -w /opt/airflow/dbt airflow-scheduler /opt/airflow/dbt-venv/bin/dbt build --full-refresh
c --profile smoke run --rm smoke -m smoke
trap - ERR
log "готово: восстановлен набор $stamp"
