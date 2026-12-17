#!/usr/bin/env bash
set -euo pipefail

timeout="${1:-600}"
# .env — формат compose, а не shell (PIPELINE_TICK_CRON=*/15 * * * * bash развернул бы в имена
# файлов): берём только нужные строки, ничего не исполняя. Переменная окружения важнее .env.
env_port() {  # $1 — переменная, $2 — порт по умолчанию
  local value="${!1:-}"
  if [[ -z "$value" && -f .env ]]; then value=$(sed -n "s/^$1=//p" .env | tail -n 1); fi
  echo "${value:-$2}"
}
admin="http://127.0.0.1:$(env_port ADMIN_HOST_PORT 8081)/healthz?deep=1"
airflow="http://127.0.0.1:$(env_port AIRFLOW_HOST_PORT 8080)/api/v2/monitor/health"
metabase="http://127.0.0.1:$(env_port METABASE_HOST_PORT 3000)/api/health"

inits=(airflow-init airflow-bootstrap admin-init)
if [[ "${WAIT_METABASE:-1}" != "0" ]]; then inits+=(metabase-init); fi

check() {  # $1 — URL, $2 — что должно быть в ответе
  grep -q "$2" < <(curl -fsS --max-time 5 "$1" 2>/dev/null)
}

init_state() {  # «exited 0», «running 0», пусто — контейнер ещё не создан
  local id
  id=$(docker compose ps -a -q "$1" 2>/dev/null | head -n 1)
  [[ -n "$id" ]] || return 0
  docker inspect -f '{{.State.Status}} {{.State.ExitCode}}' "$id" 2>/dev/null
}

deadline=$(( $(date +%s) + timeout ))
while :; do
  pending=()
  for svc in "${inits[@]}"; do
    state=$(init_state "$svc")
    case "$state" in
      "exited 0") ;;
      exited*)
        echo "Одноразовый сервис $svc завершился с ошибкой ($state):" >&2
        docker compose logs --tail=50 "$svc" >&2 || true
        exit 1
        ;;
      *) pending+=("$svc") ;;
    esac
  done
  check "$admin" '"status": "ok"' || pending+=(admin)
  check "$airflow" '"scheduler":{"status":"healthy"' || pending+=(airflow)
  if [[ "${WAIT_METABASE:-1}" != "0" ]]; then
    check "$metabase" '"ok"' || pending+=(metabase)
  fi
  if (( ${#pending[@]} == 0 )); then
    echo "Стек готов"
    exit 0
  fi
  if (( $(date +%s) > deadline )); then
    echo "Не дождались за ${timeout} с: ${pending[*]}" >&2
    exit 1
  fi
  echo "ждём: ${pending[*]}…"
  sleep 10
done
