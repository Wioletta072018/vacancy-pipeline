#!/bin/sh
set -eu

case "${1:-serve}" in
  init)
    python manage.py migrate --noinput
    python manage.py ensure_admin
    python manage.py import_config --if-empty "$PIPELINE_CONFIG_PATH"
    ;;
  serve)
    exec gunicorn vacancy_admin.wsgi:application \
      --bind 0.0.0.0:8000 \
      --workers "${GUNICORN_WORKERS:-2}" \
      --timeout 60 --graceful-timeout 30 \
      --max-requests 1000 --max-requests-jitter 100 --no-control-socket \
      --access-logfile - --error-logfile -
    ;;
  watchdog)
    exec python manage.py watchdog
    ;;
  smoke)
    shift
    exec python -m pytest -p no:cacheprovider -c /app/smoke/pytest.ini /app/smoke "$@"
    ;;
  *)
    exec "$@"
    ;;
esac
