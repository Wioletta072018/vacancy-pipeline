#!/usr/bin/env bash
set -euo pipefail
DIR="${BACKUP_DIR:-/backups}"
max=$(( (${BACKUP_INTERVAL_HOURS:-24} + 2) * 60 ))
fresh() { [[ -f "$1" && -n "$(find "$1" -mmin "-$max")" ]]; }
case "${1:-local}" in
  local) fresh "$DIR/.last_verified" || { echo "нет проверенного набора за $max мин"; exit 1; } ;;
  offsite)
    if [[ -n "${BACKUP_S3_BUCKET:-}" ]]; then
      fresh "$DIR/.last_offsite" || { echo "нет выгрузки в S3 за $max мин"; exit 1; }
    fi
    ;;
  *) echo "local или offsite"; exit 2 ;;
esac
echo ok
