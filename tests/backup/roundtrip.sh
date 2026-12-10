#!/usr/bin/env bash
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
SCRIPTS="$HERE/../../infra/backup"
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
export PGDATABASE=dwh META_PGHOST="$PGHOST" HOME="$WORK"
fail() { echo "ОШИБКА: $*" >&2; exit 1; }
counts() {  # $1 — БД dwh-копии; строки raw и control
  psql -d "$1" -tAc "select string_agg(t || '=' || n, ' ' order by t) from (
    select 'versions' t, count(*) n from raw.adzuna_job_versions union all
    select 'runs', count(*) from raw.load_runs union all
    select 'profiles', count(*) from control.search_profiles) s"
}
tables() {  # $1 — БД, $2 — владелец, $3 — пароль
  PGPASSWORD="$3" psql -U "$2" -d "$1" -tAc \
    "select count(*) from pg_tables where schemaname not in ('pg_catalog', 'information_schema')"
}

echo "== набор копий"
BACKUP_DIR="$WORK/local" BACKUP_ONCE=1 bash "$SCRIPTS/backup.sh"
stamp=$(cat "$WORK/local/.last_stamp")
[[ -f "$WORK/local/airflow-$stamp.dump" && -f "$WORK/local/metabase-$stamp.dump" ]] \
  || fail "в наборе нет копий служебных БД"

echo "== выгрузка в S3"
BACKUP_DIR="$WORK/local" bash "$SCRIPTS/offsite.sh" --once
[[ "$(cat "$WORK/local/.offsite_stamp")" == "$stamp" ]] || fail "нет отметки о выгрузке"
BACKUP_DIR="$WORK/local" bash "$SCRIPTS/healthcheck.sh" offsite >/dev/null

echo "== скачивание в пустой каталог"
got=$(BACKUP_DIR="$WORK/fetched" bash "$SCRIPTS/fetch.sh" latest | tail -n 1)
[[ "$got" == "$stamp" ]] || fail "скачан набор $got вместо $stamp"
for f in dwh airflow metabase; do
  cmp -s "$WORK/local/$f-$stamp.dump" "$WORK/fetched/$f-$stamp.dump" || fail "$f: скачанная копия отличается"
done

echo "== неверный ключ шифрования"
if BACKUP_DIR="$WORK/wrongkey" BACKUP_ENCRYPTION_PASSWORD=wrong bash "$SCRIPTS/fetch.sh" latest >/dev/null 2>&1; then
  fail "набор расшифрован чужим ключом"
fi

echo "== восстановление в чистые БД"
psql -qc "drop database if exists dwh_rt" -c "create database dwh_rt"
PGDATABASE=dwh_rt BACKUP_DIR="$WORK/fetched" bash "$SCRIPTS/restore.sh" "dwh-$stamp.dump" >/dev/null
[[ "$(counts dwh)" == "$(counts dwh_rt)" ]] || fail "DWH: $(counts dwh) ≠ $(counts dwh_rt)"
echo "   DWH: $(counts dwh_rt)"
src_af=$(tables airflow airflow "$AIRFLOW_DB_PASSWORD")
src_mb=$(tables metabase metabase "$METABASE_DB_PASSWORD")
# служебные БД восстанавливаются поверх себя (--clean): так же, как на новом сервере после make up
BACKUP_DIR="$WORK/fetched" bash "$SCRIPTS/restore.sh" "airflow-$stamp.dump" >/dev/null
BACKUP_DIR="$WORK/fetched" bash "$SCRIPTS/restore.sh" "metabase-$stamp.dump" >/dev/null
[[ "$(tables airflow airflow "$AIRFLOW_DB_PASSWORD")" == "$src_af" ]] || fail "airflow: число таблиц изменилось"
[[ "$(tables metabase metabase "$METABASE_DB_PASSWORD")" == "$src_mb" ]] || fail "metabase: число таблиц изменилось"
echo "   airflow: $src_af таблиц, metabase: $src_mb таблиц"
psql -qc "drop database dwh_rt"

echo "== подмена объекта в S3"
(
  # shellcheck source=infra/backup/lib.sh
  source "$SCRIPTS/lib.sh"
  offsite_setup
  key="s3remote:$BACKUP_S3_BUCKET/${BACKUP_S3_PREFIX:-vacancies}/$stamp/metabase-$stamp.dump.bin"
  rclone cat "$key" > "$WORK/object"
  byte=$(od -An -tu1 -j 100 -N 1 "$WORK/object" | tr -d ' ')
  printf "\\$(printf '%03o' $(( byte ^ 255 )))" | dd of="$WORK/object" bs=1 seek=100 conv=notrunc status=none
  rclone rcat "$key" < "$WORK/object"
)
if BACKUP_DIR="$WORK/tampered" bash "$SCRIPTS/fetch.sh" "$stamp" >/dev/null 2>&1; then
  fail "подменённый объект прошёл сверку"
fi

echo "== недоступный S3: ошибка за разумное время, отметка не сдвигается"
rm -f "$WORK/local/.offsite_stamp"
start=$(date +%s)
if BACKUP_DIR="$WORK/local" BACKUP_S3_ENDPOINT=http://127.0.0.1:9 bash "$SCRIPTS/offsite.sh" --once 2>/dev/null; then
  fail "выгрузка в недоступный S3 «удалась»"
fi
(( $(date +%s) - start < 120 )) || fail "ошибка недоступного S3 дольше 2 минут"
[[ ! -f "$WORK/local/.offsite_stamp" ]] || fail "отметка выгрузки сдвинулась"

echo "OK: набор $stamp — копия, S3, восстановление и отказы проверены"
