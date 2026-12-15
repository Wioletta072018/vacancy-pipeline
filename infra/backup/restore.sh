#!/usr/bin/env bash
set -euo pipefail
# shellcheck source=infra/backup/lib.sh
source "$(dirname "$0")/lib.sh"

file="${1:?Укажите файл копии, например dwh-20261202T030000Z.dump}"
[[ "$file" == /* ]] || file="$DIR/$file"
[[ -f "$file" ]] || { echo "Нет файла $file. Есть:"; ls -1 "$DIR"; exit 1; }

case "$(basename "$file")" in
  dwh-*)
    log "восстановление $file в $PGDATABASE (схемы raw и control заменяются)"
    pg_restore --clean --if-exists --no-owner -d "$PGDATABASE" "$file"
    psql -d "$PGDATABASE" -v ON_ERROR_STOP=1 <<'SQL'
alter schema raw owner to loader;
alter schema control owner to admin_app;
do $$
declare t record;
begin
  for t in select schemaname, tablename from pg_tables where schemaname in ('raw', 'control') loop
    execute format('alter table %I.%I owner to %I', t.schemaname, t.tablename,
                   case t.schemaname when 'raw' then 'loader' else 'admin_app' end);
  end loop;
end $$;
SQL
    ;;
  airflow-* | metabase-*)
    db=$(basename "$file" | cut -d- -f1)
    var="${db^^}_DB_PASSWORD"
    [[ -n "${META_PGHOST:-}" && -n "${!var:-}" ]] || { log "нужны META_PGHOST и $var"; exit 1; }
    log "восстановление $file в БД $db на $META_PGHOST"
    # объекты создаются от имени владельца БД; лишние объекты новой версии приложения остаются
    PGPASSWORD="${!var}" pg_restore -h "$META_PGHOST" -U "$db" -d "$db" \
      --clean --if-exists --no-owner --no-acl "$file"
    ;;
  *)
    log "не понимаю, куда восстанавливать $(basename "$file")"
    exit 1
    ;;
esac
log "готово: $(basename "$file")"
