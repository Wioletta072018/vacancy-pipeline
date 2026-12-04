SHELL   := /bin/bash
COMPOSE := docker compose
DAG     := vacancies_pipeline
MOCK_URL := http://mock-api:8000/v1/api
EXEC    := $(COMPOSE) exec airflow-scheduler
DBT     := $(COMPOSE) exec -w /opt/airflow/dbt airflow-scheduler /opt/airflow/dbt-venv/bin/dbt
# -T: без TTY, иначе в export_config > файл попадут \r\n
MANAGE  := $(COMPOSE) exec -T admin python manage.py
URLS    := @python3 scripts/ports.py --show

.DEFAULT_GOAL := help
.PHONY: help env setup demo open run-now up up-mock down clean ps logs trigger plan dbt freshness psql quarantine dwh-init \
        creds config-validate config-import config-export health smoke e2e backup backups restore restore-all \
        dev-install test test-integration test-admin test-dags lint

help: ## Список команд
	@grep -E '^[a-zA-Z0-9_-]+:.*?## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-17s\033[0m %s\n", $$1, $$2}'

env: ## Создать .env со случайными секретами
	@python3 scripts/init_env.py

setup: ## Пошаговая настройка: демо / реальные данные Adzuna / сервер с доменом и HTTPS
	@python3 scripts/setup.py

demo: ## Демо одной командой: стек на моке → все задания запущены → интерфейсы в браузере
	$(MAKE) up-mock
	-$(MANAGE) run_now --wait 900
	@python3 scripts/ports.py --open

open: ## Открыть админку, Airflow, Metabase и Grafana в браузере
	@python3 scripts/ports.py --open

run-now: ## Запустить задания сейчас и дождаться итога: make run-now [P="UK DE"] [H=48]
	$(MANAGE) run_now $(if $(P),--profile "$(P)") $(if $(H),--hours $(H)) --wait 900

up: env ## Поднять стек с реальным Adzuna API (ключ в .env)
	@grep -qE '^ADZUNA_APP_ID=.+' .env && grep -qE '^ADZUNA_APP_KEY=.+' .env || \
		(echo "Заполните ADZUNA_APP_ID и ADZUNA_APP_KEY в .env (https://developer.adzuna.com/signup) или запустите make up-mock" && exit 1)
	$(COMPOSE) build
	@python3 scripts/ports.py --check
	$(COMPOSE) up -d
	scripts/wait-for-stack.sh 900
	$(URLS)

up-mock: env ## Поднять стек с мок Adzuna (без ключа: синтетика и случайные сбои)
	$(COMPOSE) --profile mock build
	@python3 scripts/ports.py --check
	ADZUNA_BASE_URL=$(MOCK_URL) ADZUNA_APP_ID=mock ADZUNA_APP_KEY=mock HTTP_MIN_INTERVAL_SECONDS=0 \
		$(COMPOSE) --profile mock up -d
	scripts/wait-for-stack.sh 900
	$(URLS)

down: ## Остановить стек (данные сохраняются)
	$(COMPOSE) --profile mock down

clean: ## Остановить и удалить тома (все данные!)
	$(COMPOSE) --profile mock down -v

creds: ## Адреса, логины и пароли из .env (пароли выводятся на экран)
	@python3 scripts/ports.py --creds

ps: ## Статус сервисов
	$(COMPOSE) --profile mock ps

logs: ## Docker-логи сервиса (make logs S=airflow-scheduler); история за 30 дней — в Grafana :3001
	$(COMPOSE) logs -f --tail=200 $(S)

trigger: ## Внеочередной тик планировщика (запуск заданий — кнопкой в админке)
	$(EXEC) airflow dags trigger $(DAG)

plan: ## Каким заданиям пора прямо сейчас (только чтение)
	$(EXEC) vacancy-ingest plan

dbt: ## Любая команда dbt: make dbt ARGS="build --select fct_vacancies"
	$(DBT) $(ARGS)

freshness: ## Свежесть raw-слоя
	$(DBT) source freshness

psql: ## psql в DWH под админом
	$(COMPOSE) exec dwh psql -U dwh_admin -d dwh

quarantine: ## Карантин санитайз-зоны: причины отбраковки за 7 дней
	$(COMPOSE) exec dwh psql -U dwh_admin -d dwh -c "select reason, count(*) as versions, max(loaded_at) as last_seen \
	  from sanitized.san_adzuna__job_versions_rejected, regexp_split_to_table(reject_reasons, ',') as reason \
	  where loaded_at > now() - interval '7 days' group by reason order by versions desc"

dwh-init: ## Повторно применить роли/схемы DWH (идемпотентно, например после смены паролей)
	$(COMPOSE) exec dwh bash /docker-entrypoint-initdb.d/00_init.sh

backup: ## Внеочередной набор копий (DWH, Airflow, Metabase) с проверкой и выгрузкой в S3
	$(COMPOSE) exec -T -e BACKUP_ONCE=1 backup bash /scripts/backup.sh
	$(COMPOSE) exec -T backup-offsite bash /scripts/offsite.sh --once

backups: ## Наборы копий на сервере и в S3
	@$(COMPOSE) exec -T backup sh -c 'cd /backups && ls -1 *.dump* 2>/dev/null || echo "на сервере копий нет"'
	@$(COMPOSE) exec -T backup-offsite sh -c '[ -n "$$BACKUP_S3_BUCKET" ] && echo "в S3:" && bash /scripts/fetch.sh list || echo "S3 не настроен"'

restore: ## Только DWH из локальной копии: make restore FILE=dwh-20261202T030000Z.dump
	@test -n "$(FILE)" || ($(COMPOSE) exec backup ls -1 /backups && echo "Укажите FILE=" && exit 1)
	$(COMPOSE) stop airflow-scheduler admin
	$(COMPOSE) exec backup bash /scripts/restore.sh $(FILE)
	$(COMPOSE) start airflow-scheduler admin
	$(DBT) build --full-refresh

restore-all: ## Всё из набора: make restore-all [STAMP=20261202T030000Z] [FROM_S3=1] (см. README)
	scripts/restore_all.sh $(or $(STAMP),latest) $(if $(FROM_S3),--from-s3)

config-validate: ## Проверить config/pipeline.yaml по схеме (без БД)
	$(COMPOSE) run --rm --no-deps admin-init python manage.py validate_config

config-import: ## Применить config/pipeline.yaml к админке (ARGS=--prune / --dry-run)
	$(MANAGE) import_config $(ARGS)

config-export: ## Выгрузить конфигурацию админки в config/pipeline.export.yaml
	$(MANAGE) export_config > config/pipeline.export.yaml
	@echo "Записано: config/pipeline.export.yaml"

health: ## Все проверки watchdog разово: сервисы, диск, свежесть данных и копий, сертификат
	$(COMPOSE) exec -T watchdog python manage.py watchdog --once

smoke: ## Смоук-тесты: здоровье сервисов, вход в админку (не меняют данные)
	$(COMPOSE) --profile smoke run --rm smoke -m smoke

e2e: ## Сквозной сценарий через админку: задание → запуск → скоринг → скрытие → удаление
	$(COMPOSE) --profile smoke run --rm -e SMOKE_E2E=1 smoke -m "smoke or e2e"

dev-install: ## Локальное окружение для тестов загрузчика
	python3 -m pip install -e "ingestion[dev]"

test: ## Юнит-тесты загрузчика
	cd ingestion && python3 -m pytest -m "not integration"

test-integration: ## Интеграционные тесты (TEST_DWH_DSN под loader, TEST_DWH_ADMIN_DSN под владельцем БД)
	cd ingestion && python3 -m pytest -m integration

test-admin: ## Тесты админки (нужен Postgres: DWH_HOST, ADMIN_DB_USER с правом CREATEDB)
	cd admin && DJANGO_DEBUG=1 python3 -m pytest

test-dags: ## Целостность DAG (нужен Airflow)
	AIRFLOW_HOME=/tmp/airflow python3 -m pytest airflow/tests

lint: ## Линтеры
	cd ingestion && ruff check . && ruff format --check .
	cd admin && ruff check . && ruff format --check .
	ruff check airflow mock_api metabase scripts tests && ruff format --check airflow mock_api metabase scripts tests

