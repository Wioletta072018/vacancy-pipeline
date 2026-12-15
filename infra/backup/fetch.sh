#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=infra/backup/lib.sh
source "$(dirname "$0")/lib.sh"

offsite_enabled || { log "BACKUP_S3_BUCKET не задан"; exit 1; }
offsite_setup
what="${1:?list, latest или метка набора}"
sets=$(rclone lsf offsite: --dirs-only | sed 's#/$##' | grep -E '^[0-9]{8}T[0-9]{6}Z$' | sort || true)
if [[ "$what" == "list" ]]; then
  echo "$sets"
  exit 0
fi
stamp="$what"
if [[ "$stamp" == "latest" ]]; then stamp=$(tail -n 1 <<< "$sets"); fi
if [[ -z "$stamp" ]] || ! grep -qx "$stamp" <<< "$sets"; then
  log "в S3 нет набора «$what». Есть: $(tr '\n' ' ' <<< "$sets")"
  exit 1
fi
mkdir -p "$DIR"
log "скачиваю набор $stamp из S3"
rclone copy "offsite:$stamp" "$DIR" --include "*-$stamp.dump" -q
offsite_check "$stamp"
log "набор $stamp скачан и сверен: $(cd "$DIR" && ls -1 ./*-"$stamp".dump | tr '\n' ' ')"
echo "$stamp"
