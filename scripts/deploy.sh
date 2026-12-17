#!/usr/bin/env bash
set -euo pipefail

TAG="${1:?тег релиза}"
BUNDLE="${2:?архив релиза}"
ROOT="${DEPLOY_ROOT:-/opt/vacancies}"
PREFIX="${IMAGE_PREFIX:?IMAGE_PREFIX, например ghcr.io/acme/vacancy-pipeline}"
WAIT_TIMEOUT="${WAIT_TIMEOUT:-900}"
WAIT_CMD="${WAIT_CMD:-scripts/wait-for-stack.sh}"

log() { echo "$(date -u +%FT%TZ) deploy: $*"; }

compose() {  # каталог релиза, тег, аргументы docker compose
  local dir="$1" tag="$2"; shift 2
  (cd "$dir" && IMAGE_PREFIX="$PREFIX" IMAGE_TAG="$tag" docker compose "$@")
}

bring_up() {  # $1 — каталог релиза, $2 — тег, дальше — дополнительные флаги up
  local dir="$1" tag="$2"; shift 2
  compose "$dir" "$tag" pull --quiet
  compose "$dir" "$tag" up -d --no-build --remove-orphans "$@"
  (cd "$dir" && $WAIT_CMD "$WAIT_TIMEOUT")
  compose "$dir" "$tag" run --rm --no-deps smoke -m smoke
}

mkdir -p "$ROOT/releases" "$ROOT/shared"
[[ -f "$ROOT/shared/.env" ]] || { log "нет $ROOT/shared/.env — создайте его по .env.example"; exit 1; }
env_mode=$(stat -c '%a' "$ROOT/shared/.env")
if (( 8#$env_mode & 8#077 )); then
  log "у $ROOT/shared/.env права $env_mode: секреты читает не только владелец — chmod 600"
  exit 1
fi

previous_dir=""
previous_tag=""
if [[ -L "$ROOT/current" ]]; then
  previous_dir=$(readlink -f "$ROOT/current")
  previous_tag=$(basename "$previous_dir")
fi
if [[ "$previous_tag" == "$TAG" ]]; then
  log "релиз $TAG уже работает — повторный деплой того же тега"
fi

# 1. Копия DWH, если стек уже работает
if [[ -n "$previous_dir" ]] && grep -q backup < <(compose "$previous_dir" "$previous_tag" ps --status running backup); then
  log "резервная копия перед деплоем"
  compose "$previous_dir" "$previous_tag" exec -T -e BACKUP_ONCE=1 backup bash /scripts/backup.sh
fi

# 2. Код релиза
release="$ROOT/releases/$TAG"
rm -rf "$release.tmp" && mkdir -p "$release.tmp"
tar -xzf "$BUNDLE" -C "$release.tmp"
ln -sf "$ROOT/shared/.env" "$release.tmp/.env"
rm -rf "$release" && mv "$release.tmp" "$release"

# 3. Запуск. Для того же тега каталог создан заново, а конфиг compose не изменился:
# без --force-recreate контейнеры остались бы с bind-mount'ами на удалённые файлы.
recreate=()
if [[ "$previous_tag" == "$TAG" ]]; then recreate=(--force-recreate); fi
log "запуск $TAG"
if bring_up "$release" "$TAG" "${recreate[@]}"; then
  ln -sfn "$release" "$ROOT/current"
  log "релиз $TAG работает, смоук-тесты пройдены"
  # пять последних релизов
  find "$ROOT/releases" -mindepth 1 -maxdepth 1 -type d -printf '%T@ %p\n' \
    | sort -rn | tail -n +6 | cut -d' ' -f2- | xargs -r -d '\n' rm -rf
  exit 0
fi

# 4. Откат
log "ОШИБКА: $TAG не прошёл проверку"
compose "$release" "$TAG" logs --tail=100 || true
if [[ -z "$previous_dir" || "$previous_tag" == "$TAG" ]]; then
  log "откатываться некуда (первый деплой или повтор того же тега) — стек оставлен для разбора"
  exit 1
fi
log "откат на $previous_tag"
if bring_up "$previous_dir" "$previous_tag"; then
  log "откат выполнен: работает $previous_tag"
else
  log "КРИТИЧНО: откат на $previous_tag тоже не прошёл смоук — нужен человек"
fi
exit 1
