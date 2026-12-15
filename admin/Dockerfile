# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DJANGO_SETTINGS_MODULE=vacancy_admin.settings \
    PIPELINE_CONFIG_PATH=/app/config/pipeline.yaml

WORKDIR /app/admin
COPY admin/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt

COPY admin/ /app/admin/
COPY config/ /app/config/
COPY tests/smoke/ /app/smoke/
RUN DJANGO_SECRET_KEY=build-only python manage.py collectstatic --noinput -v0 \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app \
    && chmod +x /app/admin/docker-entrypoint.sh

USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"
ENTRYPOINT ["/app/admin/docker-entrypoint.sh"]
CMD ["serve"]
