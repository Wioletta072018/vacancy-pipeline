from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name: str, default: str = "") -> str:
    """Пустая переменная — как незаданная: compose передаёт `${VAR:-}` пустой строкой."""
    return (os.environ.get(name) or default).strip()


def env_bool(name: str, default: bool = False) -> bool:
    value = env(name)
    return default if not value else value.lower() in {"1", "true", "yes", "on"}


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in env(name, default).split(",") if item.strip()]


DEBUG = env_bool("DJANGO_DEBUG")
SECRET_KEY = env("DJANGO_SECRET_KEY") or ("dev-insecure-key" if DEBUG else "")
if not SECRET_KEY:
    raise RuntimeError("Не задан DJANGO_SECRET_KEY")
# Домен за HTTPS-прокси (infra/proxy/Caddyfile): админка — admin.<домен>, Airflow — airflow.<домен>
PUBLIC_DOMAIN = env("PUBLIC_DOMAIN").lower().rstrip(".")
PUBLIC_ADMIN_HOST = f"admin.{PUBLIC_DOMAIN}" if PUBLIC_DOMAIN else ""

# 127.0.0.1 — healthcheck контейнера, admin — имя сервиса для смоук-тестов
ALLOWED_HOSTS = list(
    dict.fromkeys(
        [
            *env_list("DJANGO_ALLOWED_HOSTS", "localhost"),
            *([PUBLIC_ADMIN_HOST] if PUBLIC_ADMIN_HOST else []),
            "127.0.0.1",
            "admin",
        ]
    )
)
CSRF_TRUSTED_ORIGINS = list(
    dict.fromkeys(
        [
            *env_list("DJANGO_CSRF_TRUSTED_ORIGINS", "http://localhost:8081"),
            *([f"https://{PUBLIC_ADMIN_HOST}"] if PUBLIC_ADMIN_HOST else []),
        ]
    )
)

INSTALLED_APPS = [
    "control",  # первым: переопределяет шаблоны admin/*
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "vacancy_admin.urls"
WSGI_APPLICATION = "vacancy_admin.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "HOST": env("DWH_HOST", "dwh"),
        "PORT": env("DWH_PORT", "5432"),
        "NAME": env("DWH_DB", "dwh"),
        "USER": env("ADMIN_DB_USER", "admin_app"),
        "PASSWORD": env("ADMIN_DB_PASSWORD"),
        "CONN_MAX_AGE": int(env("DJANGO_CONN_MAX_AGE", "60")),
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {
            "options": "-c search_path=control,public -c statement_timeout=30000",
            "connect_timeout": 10,
            "application_name": "admin",
        },
        "TEST": {"NAME": env("DJANGO_TEST_DB", "test_admin")},
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "ru"
TIME_ZONE = env("ADMIN_TIME_ZONE", "UTC")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        )
    },
}

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_AGE = 8 * 3600
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
LOGIN_URL = "admin:login"

# За TLS-прокси: cookie только по HTTPS, схема запроса — из X-Forwarded-Proto прокси.
# С PUBLIC_DOMAIN включается само; DJANGO_HTTPS=0 выключает.
HTTPS = env_bool("DJANGO_HTTPS", default=bool(PUBLIC_DOMAIN))
if HTTPS:
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

AIRFLOW_API_URL = env("AIRFLOW_API_URL", "http://airflow-apiserver:8080").rstrip("/")
# ссылки на интерфейс Airflow из админки (открываются в браузере оператора)
AIRFLOW_UI_URL = env(
    "AIRFLOW_UI_URL",
    f"https://airflow.{PUBLIC_DOMAIN}"
    if PUBLIC_DOMAIN
    else f"http://localhost:{env('AIRFLOW_HOST_PORT', '8080')}",
).rstrip("/")
AIRFLOW_API_USER = env("AIRFLOW_API_USER", "admin-panel")
AIRFLOW_API_PASSWORD = env("AIRFLOW_API_PASSWORD")
AIRFLOW_DAG_ID = env("AIRFLOW_DAG_ID", "vacancies_pipeline")
AIRFLOW_TIMEOUT_SECONDS = float(env("AIRFLOW_TIMEOUT_SECONDS", "5"))
SCHEDULER_TICK_MINUTES = int(env("SCHEDULER_TICK_MINUTES", "15"))

PIPELINE_CONFIG_PATH = env(
    "PIPELINE_CONFIG_PATH", str(BASE_DIR.parent / "config" / "pipeline.yaml")
)
ADMIN_VERSION = env("APP_VERSION", "dev")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"},
    },
    "handlers": {"stdout": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["stdout"], "level": env("LOG_LEVEL", "INFO")},
    "loggers": {
        "django.db.backends": {"level": "WARNING"},
    },
}
