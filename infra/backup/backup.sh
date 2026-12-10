#!/usr/bin/env bash
set -uo pipefail
# shellcheck source=infra/backup/lib.sh
source "$(dirname "$0")/lib.sh"
export PGOPTIONS="${PGOPTIONS:-} -c client_min_messages=warning"  # без NOTICE от dropdb --if-exists

INTERVAL_HOURS="${BACKUP_INTERVAL_HOURS:-24}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-7}"
LOOP_SECONDS="${BACKUP_LOOP_SECONDS:-900}"
# raw только дописывается: строк не меньше, чем до дампа, и не больше, чем после.
# control правят операторы: копия не пустая, если таблица не пустая.
APPEND_ONLY=(raw.adzuna_job_versions raw.load_runs raw.search_hits)
MUTABLE=(control.search_profiles control.scoring_models control.scoring_rules)
USER_TABLES="select count(*) from pg_tables where schemaname not in ('pg_catalog', 'information_schema')"

count_rows() {  # $1 — база, $2 — таблица; -1, если таблицы нет
  local exists
  exists=$(psql -d "$1" -tAc "select to_regclass('$2') is not null") || return 1
  if [[ "$exists" == "t" ]]; then psql -d "$1" -tAc "select count(*) from $2"; else echo -1; fi
}

broken() {  # $1 — файл копии, $2 — временная БД, $3 — причина
  log "ОШИБКА: $3"
  mv "$1" "$1.broken"
  dropdb --if-exists "$2"
  return 1
}

fresh_db() {  # $1 — имя временной БД на сервере DWH
  dropdb --if-exists "$1" && createdb "$1" || { log "не создать $1"; return 1; }
}

backup_dwh() {  # $1 — метка
  local file="$DIR/dwh-$1.dump" check="${PGDATABASE}_restore_check" table before after dst
  local -A rows_before=()
  for table in "${APPEND_ONLY[@]}" "${MUTABLE[@]}"; do
    rows_before[$table]=$(count_rows "$PGDATABASE" "$table") || return 1
  done
  log "копия DWH → $file"
  pg_dump -Fc --schema=raw --schema=control -f "$file.partial" || { log "pg_dump DWH упал"; return 1; }
  mv "$file.partial" "$file"

  fresh_db "$check" || return 1
  pg_restore --no-owner --no-acl -d "$check" "$file" || { broken "$file" "$check" "DWH: копия не восстанавливается"; return 1; }
  for table in "${APPEND_ONLY[@]}" "${MUTABLE[@]}"; do
    before=${rows_before[$table]}
    after=$(count_rows "$PGDATABASE" "$table") || return 1
    dst=$(count_rows "$check" "$table") || return 1
    if [[ " ${APPEND_ONLY[*]} " == *" $table "* ]]; then
      if (( dst < before || dst > after )); then
        broken "$file" "$check" "$table — в копии $dst строк, в DWH $before до дампа и $after после"
        return 1
      fi
    elif (( before > 0 && after > 0 && dst <= 0 )); then
      broken "$file" "$check" "$table — копия пустая, в DWH $before → $after строк"; return 1
    fi
    log "  $table: $dst строк (в DWH $before до дампа, $after после)"
  done
  dropdb --if-exists "$check"
}

backup_meta() {  # $1 — БД и её владелец (airflow | metabase), $2 — пароль владельца, $3 — метка
  local db="$1" file="$DIR/$1-$3.dump" check="$1_restore_check" src dst
  if [[ -z "$2" ]]; then log "нет пароля владельца БД $db"; return 1; fi
  log "копия $db → $file"
  PGPASSWORD="$2" pg_dump -h "$META_PGHOST" -U "$db" -d "$db" -Fc -f "$file.partial" \
    || { log "pg_dump $db упал"; return 1; }
  mv "$file.partial" "$file"
  src=$(PGPASSWORD="$2" psql -h "$META_PGHOST" -U "$db" -d "$db" -tAc "$USER_TABLES") || return 1

  fresh_db "$check" || return 1
  pg_restore --no-owner --no-acl -d "$check" "$file" || { broken "$file" "$check" "$db: копия не восстанавливается"; return 1; }
  dst=$(psql -d "$check" -tAc "$USER_TABLES") || return 1
  if (( dst != src )); then
    broken "$file" "$check" "$db — в копии $dst таблиц, в источнике $src"; return 1
  fi
  log "  $db: $dst таблиц"
  dropdb --if-exists "$check"
}

backup_once() {
  local stamp
  stamp=$(date -u +%Y%m%dT%H%M%SZ)
  backup_dwh "$stamp" || return 1
  if [[ -n "${META_PGHOST:-}" ]]; then
    backup_meta airflow "${AIRFLOW_DB_PASSWORD:-}" "$stamp" || return 1
    backup_meta metabase "${METABASE_DB_PASSWORD:-}" "$stamp" || return 1
  fi
  echo "$stamp" > "$DIR/.last_stamp"
  date -u +%FT%TZ > "$DIR/.last_verified"
  find "$DIR" -maxdepth 1 -name '*-*.dump*' -mtime "+$RETENTION_DAYS" -print -delete
  log "набор $stamp готов: $(du -ch "$DIR"/*-"$stamp".dump | tail -n 1 | cut -f1)"
}

due() {  # пора делать новый набор
  [[ ! -f "$DIR/.last_verified" ]] || [[ -n "$(find "$DIR/.last_verified" -mmin "+$(( INTERVAL_HOURS * 60 - 5 ))")" ]]
}

mkdir -p "$DIR"
if [[ "${BACKUP_ONCE:-0}" == "1" ]]; then
  backup_once
  exit $?
fi
while true; do
  if due; then backup_once || log "набор не удался — повтор через $(( LOOP_SECONDS / 60 )) мин"; fi
  sleep "$LOOP_SECONDS"
done
