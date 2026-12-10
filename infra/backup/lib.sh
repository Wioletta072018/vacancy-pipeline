# shellcheck shell=bash

DIR="${BACKUP_DIR:-/backups}"

log() { echo "$(date -u +%FT%TZ) backup: $*" >&2; }

offsite_enabled() { [[ -n "${BACKUP_S3_BUCKET:-}" ]]; }

# rclone настраивается переменными окружения: s3remote — бакет, offsite — шифрующая обёртка
# над ним (crypt). Имена файлов не шифруются, чтобы наборы было видно в консоли S3.
offsite_setup() {
  if [[ -z "${BACKUP_ENCRYPTION_PASSWORD:-}" ]]; then
    log "задан BACKUP_S3_BUCKET, но пуст BACKUP_ENCRYPTION_PASSWORD — без шифрования в S3 не выгружаю"
    return 1
  fi
  export RCLONE_CONFIG=/dev/null  # вся настройка — в переменных, файл конфигурации не нужен
  # недоступный S3 — ошибка за минуты, а не зависание: следующая попытка будет через цикл
  export RCLONE_RETRIES="${RCLONE_RETRIES:-3}" RCLONE_LOW_LEVEL_RETRIES="${RCLONE_LOW_LEVEL_RETRIES:-3}"
  export RCLONE_CONTIMEOUT="${RCLONE_CONTIMEOUT:-15s}" RCLONE_TIMEOUT="${RCLONE_TIMEOUT:-2m}"
  export RCLONE_CONFIG_S3REMOTE_TYPE=s3
  export RCLONE_CONFIG_S3REMOTE_PROVIDER="${BACKUP_S3_PROVIDER:-AWS}"
  export RCLONE_CONFIG_S3REMOTE_REGION="${BACKUP_S3_REGION:-}"
  export RCLONE_CONFIG_S3REMOTE_ENDPOINT="${BACKUP_S3_ENDPOINT:-}"
  export RCLONE_CONFIG_S3REMOTE_NO_CHECK_BUCKET=true  # бакет создаётся заранее
  if [[ -n "${BACKUP_S3_ACCESS_KEY_ID:-}" ]]; then
    export RCLONE_CONFIG_S3REMOTE_ACCESS_KEY_ID="$BACKUP_S3_ACCESS_KEY_ID"
    export RCLONE_CONFIG_S3REMOTE_SECRET_ACCESS_KEY="${BACKUP_S3_SECRET_ACCESS_KEY:-}"
  else
    export RCLONE_CONFIG_S3REMOTE_ENV_AUTH=true  # IAM-роль сервера
  fi
  export RCLONE_CONFIG_OFFSITE_TYPE=crypt
  export RCLONE_CONFIG_OFFSITE_REMOTE="s3remote:${BACKUP_S3_BUCKET}/${BACKUP_S3_PREFIX:-vacancies}"
  export RCLONE_CONFIG_OFFSITE_FILENAME_ENCRYPTION=off
  export RCLONE_CONFIG_OFFSITE_DIRECTORY_NAME_ENCRYPTION=false
  RCLONE_CONFIG_OFFSITE_PASSWORD=$(printf '%s' "$BACKUP_ENCRYPTION_PASSWORD" | rclone obscure -) || return 1
  export RCLONE_CONFIG_OFFSITE_PASSWORD
}

# Сверяет файлы набора в $DIR с копией в S3 по контрольным суммам (без расшифровки всего набора)
offsite_check() {  # $1 — метка набора
  rclone cryptcheck "$DIR" "offsite:$1" --include "*-$1.dump" -q
}
