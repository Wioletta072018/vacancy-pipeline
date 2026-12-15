#!/usr/bin/env bash
set -uo pipefail
# shellcheck source=infra/backup/lib.sh
source "$(dirname "$0")/lib.sh"

LOOP_SECONDS="${BACKUP_LOOP_SECONDS:-900}"
S3_RETENTION_DAYS="${BACKUP_S3_RETENTION_DAYS:-30}"

upload_pending() {
  local stamp
  stamp=$(cat "$DIR/.last_stamp" 2>/dev/null) || { log "проверенных наборов ещё нет"; return 0; }
  [[ "$(cat "$DIR/.offsite_stamp" 2>/dev/null)" == "$stamp" ]] && return 0
  offsite_setup || return 1
  log "выгрузка набора $stamp в S3"
  rclone copy "$DIR" "offsite:$stamp" --include "*-$stamp.dump" -q || { log "выгрузка в S3 не удалась"; return 1; }
  offsite_check "$stamp" || { log "копия в S3 не совпала с локальной"; return 1; }
  echo "$stamp" > "$DIR/.offsite_stamp"
  date -u +%FT%TZ > "$DIR/.last_offsite"
  log "набор $stamp в S3 и сверен"
  if (( S3_RETENTION_DAYS > 0 )); then
    { rclone delete offsite: --min-age "${S3_RETENTION_DAYS}d" -q && rclone rmdirs offsite: --leave-root -q; } \
      || log "не удалось удалить из S3 наборы старше $S3_RETENTION_DAYS дн."
  fi
}

if ! offsite_enabled; then
  log "BACKUP_S3_BUCKET не задан — копии остаются только на этом сервере"
  [[ "${1:-}" == "--once" ]] && exit 0
  exec sleep infinity
fi
if [[ "${1:-}" == "--once" ]]; then
  upload_pending
  exit $?
fi
while true; do
  upload_pending || log "S3: повтор через $(( LOOP_SECONDS / 60 )) мин"
  sleep "$LOOP_SECONDS"
done
