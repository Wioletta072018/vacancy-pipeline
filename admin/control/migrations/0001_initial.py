import django.core.validators
import django.db.models.deletion
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="LoadRun",
            fields=[
                (
                    "load_id",
                    models.BigIntegerField(
                        primary_key=True, serialize=False, verbose_name="ID"
                    ),
                ),
                (
                    "search_profile_id",
                    models.BigIntegerField(null=True, verbose_name="Задание"),
                ),
                (
                    "run_request_id",
                    models.BigIntegerField(null=True, verbose_name="Заявка"),
                ),
                (
                    "dag_run_id",
                    models.TextField(null=True, verbose_name="Прогон Airflow"),
                ),
                ("window_start", models.DateTimeField(verbose_name="Окно с")),
                ("window_end", models.DateTimeField(verbose_name="Окно по")),
                ("status", models.TextField(verbose_name="Статус")),
                ("started_at", models.DateTimeField(verbose_name="Начата")),
                (
                    "finished_at",
                    models.DateTimeField(null=True, verbose_name="Завершена"),
                ),
                ("requests", models.IntegerField(verbose_name="Запросов к API")),
                ("pages", models.IntegerField(verbose_name="Страниц")),
                ("fetched", models.IntegerField(verbose_name="Получено")),
                ("inserted", models.IntegerField(verbose_name="Новых версий")),
                ("skipped", models.IntegerField(verbose_name="Уже были")),
                (
                    "truncated",
                    models.BooleanField(verbose_name="Окно покрыто частично"),
                ),
                ("error", models.TextField(null=True, verbose_name="Ошибка")),
                (
                    "stop_reasons",
                    models.TextField(null=True, verbose_name="Причины остановки"),
                ),
            ],
            options={
                "verbose_name": "Загрузка",
                "verbose_name_plural": "Журнал загрузок",
                "db_table": 'raw"."load_runs',
                "ordering": ["-load_id"],
                "managed": False,
            },
        ),
        migrations.CreateModel(
            name="ScoredVacancy",
            fields=[
                ("score_id", models.TextField(primary_key=True, serialize=False)),
                ("search_profile_id", models.BigIntegerField(verbose_name="Задание")),
                ("profile_name", models.TextField(verbose_name="Задание")),
                ("scoring_model_name", models.TextField(verbose_name="Модель")),
                ("vacancy_id", models.TextField(verbose_name="Вакансия")),
                ("job_title", models.TextField(verbose_name="Название")),
                (
                    "employer_name",
                    models.TextField(null=True, verbose_name="Работодатель"),
                ),
                ("location_name", models.TextField(null=True, verbose_name="Где")),
                ("country_code", models.TextField(verbose_name="Страна")),
                ("seniority", models.TextField(null=True, verbose_name="Уровень")),
                (
                    "salary_from",
                    models.DecimalField(
                        decimal_places=2,
                        max_digits=14,
                        null=True,
                        verbose_name="Зарплата от",
                    ),
                ),
                (
                    "salary_to",
                    models.DecimalField(
                        decimal_places=2,
                        max_digits=14,
                        null=True,
                        verbose_name="Зарплата до",
                    ),
                ),
                ("currency_code", models.TextField(null=True, verbose_name="Валюта")),
                (
                    "is_salary_predicted",
                    models.BooleanField(null=True, verbose_name="Оценка Adzuna"),
                ),
                (
                    "published_at",
                    models.DateTimeField(null=True, verbose_name="Опубликована"),
                ),
                ("vacancy_url", models.TextField(null=True, verbose_name="Ссылка")),
                (
                    "score",
                    models.DecimalField(
                        decimal_places=2, max_digits=8, verbose_name="Скоринг"
                    ),
                ),
                (
                    "rule_points",
                    models.DecimalField(
                        decimal_places=2, max_digits=8, verbose_name="Правила"
                    ),
                ),
                (
                    "salary_points",
                    models.DecimalField(
                        decimal_places=2, max_digits=8, verbose_name="Зарплата"
                    ),
                ),
                (
                    "freshness_points",
                    models.DecimalField(
                        decimal_places=2, max_digits=8, verbose_name="Свежесть"
                    ),
                ),
                (
                    "matched_rules",
                    models.TextField(null=True, verbose_name="Сработавшие правила"),
                ),
                ("rank_in_profile", models.IntegerField(verbose_name="Место")),
                ("is_hidden", models.BooleanField(verbose_name="Скрыта")),
                (
                    "duplicates_in_group",
                    models.IntegerField(verbose_name="Копий на других сайтах"),
                ),
                ("scored_at", models.DateTimeField(verbose_name="Посчитано")),
            ],
            options={
                "verbose_name": "Вакансия по скорингу",
                "verbose_name_plural": "Вакансии по скорингу",
                "db_table": 'marts"."fct_vacancy_scores',
                "ordering": ["search_profile_id", "rank_in_profile"],
                "managed": False,
            },
        ),
        migrations.CreateModel(
            name="PipelineSettings",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "scheduler_enabled",
                    models.BooleanField(
                        default=True,
                        help_text="Выключите, чтобы остановить скрапинг по расписанию. Кнопка «Запустить сейчас» продолжит работать.",
                        verbose_name="Планировщик включён",
                    ),
                ),
                (
                    "daily_request_budget",
                    models.PositiveIntegerField(
                        default=240,
                        help_text="Общий на все задания, скользящие 24 часа. Бесплатный ключ Adzuna ≈ 250 в сутки.",
                        validators=[
                            django.core.validators.MinValueValidator(1),
                            django.core.validators.MaxValueValidator(100000),
                        ],
                        verbose_name="Лимит запросов к API в сутки",
                    ),
                ),
                (
                    "max_requests_per_run",
                    models.PositiveIntegerField(
                        default=80,
                        validators=[
                            django.core.validators.MinValueValidator(1),
                            django.core.validators.MaxValueValidator(10000),
                        ],
                        verbose_name="Максимум запросов на одну загрузку",
                    ),
                ),
                (
                    "initial_lookback_days",
                    models.PositiveSmallIntegerField(
                        default=7,
                        help_text="Для нового задания: за сколько дней загрузить вакансии в первый раз.",
                        validators=[
                            django.core.validators.MinValueValidator(1),
                            django.core.validators.MaxValueValidator(30),
                        ],
                        verbose_name="Глубина первой загрузки, дней",
                    ),
                ),
                (
                    "overlap_minutes",
                    models.PositiveSmallIntegerField(
                        default=60,
                        help_text="Окно каждой загрузки начинается чуть раньше конца прошлого — страховка от задержки индексации. Дубли отсекает идемпотентная вставка.",
                        validators=[django.core.validators.MaxValueValidator(1440)],
                        verbose_name="Нахлёст окна, минут",
                    ),
                ),
                (
                    "updated_at",
                    models.DateTimeField(auto_now=True, verbose_name="Изменено"),
                ),
            ],
            options={
                "verbose_name": "Настройки пайплайна",
                "verbose_name_plural": "Настройки пайплайна",
                "db_table": "pipeline_settings",
            },
        ),
        migrations.CreateModel(
            name="HiddenVacancy",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "vacancy_id",
                    models.CharField(
                        max_length=64, unique=True, verbose_name="Вакансия"
                    ),
                ),
                (
                    "job_title",
                    models.CharField(
                        blank=True, max_length=300, verbose_name="Название"
                    ),
                ),
                (
                    "reason",
                    models.CharField(
                        blank=True, max_length=200, verbose_name="Причина"
                    ),
                ),
                (
                    "hidden_at",
                    models.DateTimeField(auto_now_add=True, verbose_name="Когда"),
                ),
                (
                    "hidden_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="Кто скрыл",
                    ),
                ),
            ],
            options={
                "verbose_name": "Скрытая вакансия",
                "verbose_name_plural": "Скрытые вакансии",
                "db_table": "hidden_vacancies",
                "ordering": ["-hidden_at"],
            },
        ),
        migrations.CreateModel(
            name="ScoringModel",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "name",
                    models.CharField(
                        max_length=100, unique=True, verbose_name="Название"
                    ),
                ),
                ("description", models.TextField(blank=True, verbose_name="Описание")),
                (
                    "is_default",
                    models.BooleanField(
                        default=False,
                        help_text="Используется заданиями, у которых модель не выбрана.",
                        verbose_name="По умолчанию",
                    ),
                ),
                (
                    "salary_weight",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("30"),
                        help_text="Сколько баллов даёт зарплата не ниже целевой (целевая задаётся в задании).",
                        max_digits=6,
                        validators=[
                            django.core.validators.MinValueValidator(0),
                            django.core.validators.MaxValueValidator(100),
                        ],
                        verbose_name="Вес зарплаты",
                    ),
                ),
                (
                    "freshness_weight",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("20"),
                        max_digits=6,
                        validators=[
                            django.core.validators.MinValueValidator(0),
                            django.core.validators.MaxValueValidator(100),
                        ],
                        verbose_name="Вес свежести",
                    ),
                ),
                (
                    "freshness_half_life_days",
                    models.DecimalField(
                        decimal_places=1,
                        default=Decimal("7"),
                        help_text="Через столько дней баллы за свежесть уменьшаются вдвое.",
                        max_digits=5,
                        validators=[
                            django.core.validators.MinValueValidator(Decimal("0.5")),
                            django.core.validators.MaxValueValidator(365),
                        ],
                        verbose_name="Период полураспада свежести, дней",
                    ),
                ),
                (
                    "predicted_salary_penalty",
                    models.DecimalField(
                        decimal_places=2,
                        default=Decimal("5"),
                        help_text="Вычитается, если зарплату не указал работодатель, а оценил Adzuna.",
                        max_digits=6,
                        validators=[
                            django.core.validators.MinValueValidator(0),
                            django.core.validators.MaxValueValidator(100),
                        ],
                        verbose_name="Штраф за оценочную зарплату",
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(auto_now_add=True, verbose_name="Создано"),
                ),
                (
                    "updated_at",
                    models.DateTimeField(auto_now=True, verbose_name="Изменено"),
                ),
            ],
            options={
                "verbose_name": "Модель скоринга",
                "verbose_name_plural": "Модели скоринга",
                "db_table": "scoring_models",
                "ordering": ["name"],
                "constraints": [
                    models.UniqueConstraint(
                        condition=models.Q(("is_default", True)),
                        fields=("is_default",),
                        name="scoring_models_one_default",
                    )
                ],
            },
        ),
        migrations.CreateModel(
            name="ScoringRule",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "field",
                    models.CharField(
                        choices=[
                            ("title", "Название вакансии"),
                            ("description", "Описание"),
                            ("employer", "Работодатель"),
                            ("location", "Город / регион"),
                            ("category", "Категория Adzuna"),
                            ("contract_type", "Тип договора (permanent / contract)"),
                            ("contract_time", "Занятость (full_time / part_time)"),
                            ("seniority", "Уровень (Junior / Middle / Senior / Lead+)"),
                            (
                                "role_family",
                                "Семейство роли (Data Engineer, Data Analyst…)",
                            ),
                        ],
                        max_length=32,
                        verbose_name="Поле",
                    ),
                ),
                (
                    "match_type",
                    models.CharField(
                        choices=[
                            ("contains", "содержит"),
                            ("equals", "равно"),
                            ("regex", "регулярное выражение"),
                        ],
                        default="contains",
                        max_length=16,
                        verbose_name="Условие",
                    ),
                ),
                (
                    "value",
                    models.CharField(
                        help_text="Без учёта регистра. Для регулярки — синтаксис Postgres.",
                        max_length=200,
                        verbose_name="Значение",
                    ),
                ),
                (
                    "points",
                    models.DecimalField(
                        decimal_places=2,
                        help_text="Отрицательные — штраф.",
                        max_digits=6,
                        validators=[
                            django.core.validators.MinValueValidator(-100),
                            django.core.validators.MaxValueValidator(100),
                        ],
                        verbose_name="Баллы",
                    ),
                ),
                ("enabled", models.BooleanField(default=True, verbose_name="Включено")),
                (
                    "position",
                    models.PositiveSmallIntegerField(default=0, verbose_name="Порядок"),
                ),
                (
                    "scoring_model",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="rules",
                        to="control.scoringmodel",
                        verbose_name="Модель",
                    ),
                ),
            ],
            options={
                "verbose_name": "Правило скоринга",
                "verbose_name_plural": "Правила скоринга",
                "db_table": "scoring_rules",
                "ordering": ["position", "id"],
            },
        ),
        migrations.CreateModel(
            name="SearchProfile",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "name",
                    models.CharField(
                        max_length=120, unique=True, verbose_name="Название"
                    ),
                ),
                (
                    "enabled",
                    models.BooleanField(
                        default=True,
                        help_text="Выключенное задание не запускается по расписанию.",
                        verbose_name="Включено",
                    ),
                ),
                (
                    "country",
                    models.CharField(
                        choices=[
                            ("gb", "Великобритания"),
                            ("de", "Германия"),
                            ("nl", "Нидерланды"),
                            ("pl", "Польша"),
                            ("fr", "Франция"),
                            ("us", "США"),
                            ("at", "Австрия"),
                            ("ch", "Швейцария"),
                            ("es", "Испания"),
                            ("it", "Италия"),
                            ("be", "Бельгия"),
                            ("ca", "Канада"),
                            ("au", "Австралия"),
                            ("nz", "Новая Зеландия"),
                            ("sg", "Сингапур"),
                            ("in", "Индия"),
                            ("br", "Бразилия"),
                            ("mx", "Мексика"),
                            ("za", "ЮАР"),
                        ],
                        max_length=2,
                        verbose_name="Страна",
                    ),
                ),
                (
                    "what",
                    models.CharField(
                        help_text="Все слова должны встретиться в вакансии, например: data engineer",
                        max_length=200,
                        verbose_name="Ключевые слова",
                    ),
                ),
                (
                    "what_exclude",
                    models.CharField(
                        blank=True,
                        help_text="Например: intern junior",
                        max_length=200,
                        verbose_name="Исключить слова",
                    ),
                ),
                (
                    "location",
                    models.CharField(
                        blank=True,
                        help_text="Пусто — вся страна.",
                        max_length=100,
                        verbose_name="Город или регион",
                    ),
                ),
                (
                    "category",
                    models.CharField(
                        blank=True,
                        default="it-jobs",
                        help_text="Тег категории (it-jobs, engineering-jobs…). Пусто — все категории.",
                        max_length=64,
                        verbose_name="Категория Adzuna",
                    ),
                ),
                (
                    "interval_hours",
                    models.PositiveSmallIntegerField(
                        default=1,
                        help_text="Как часто запускать: 1 — каждый час, 24 — раз в сутки.",
                        validators=[
                            django.core.validators.MinValueValidator(1),
                            django.core.validators.MaxValueValidator(168),
                        ],
                        verbose_name="Интервал скрапинга, часов",
                    ),
                ),
                (
                    "max_pages",
                    models.PositiveSmallIntegerField(
                        default=5,
                        help_text="По 50 вакансий на странице. Ограничивает расход лимита API.",
                        validators=[
                            django.core.validators.MinValueValidator(1),
                            django.core.validators.MaxValueValidator(100),
                        ],
                        verbose_name="Страниц за запуск",
                    ),
                ),
                (
                    "salary_target",
                    models.DecimalField(
                        blank=True,
                        decimal_places=2,
                        help_text="В валюте страны. Зарплата не ниже целевой даёт полный вес зарплаты в скоринге.",
                        max_digits=12,
                        null=True,
                        validators=[django.core.validators.MinValueValidator(1)],
                        verbose_name="Целевая зарплата в год",
                    ),
                ),
                (
                    "created_at",
                    models.DateTimeField(auto_now_add=True, verbose_name="Создано"),
                ),
                (
                    "updated_at",
                    models.DateTimeField(auto_now=True, verbose_name="Изменено"),
                ),
                (
                    "scoring_model",
                    models.ForeignKey(
                        blank=True,
                        help_text="Пусто — модель по умолчанию.",
                        null=True,
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="profiles",
                        to="control.scoringmodel",
                        verbose_name="Модель скоринга",
                    ),
                ),
            ],
            options={
                "verbose_name": "Поисковое задание",
                "verbose_name_plural": "Поисковые задания",
                "db_table": "search_profiles",
                "ordering": ["name"],
            },
        ),
        migrations.CreateModel(
            name="RunRequest",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "kind",
                    models.CharField(
                        choices=[
                            ("scrape", "Скрапинг"),
                            ("rescore", "Пересчёт скоринга"),
                        ],
                        default="scrape",
                        max_length=16,
                        verbose_name="Что сделать",
                    ),
                ),
                (
                    "scope",
                    models.CharField(
                        choices=[
                            ("profile", "Одно задание"),
                            ("all", "Все включённые задания"),
                        ],
                        default="profile",
                        max_length=16,
                        verbose_name="Охват",
                    ),
                ),
                (
                    "profile_name",
                    models.CharField(
                        blank=True,
                        max_length=120,
                        verbose_name="Задание (на момент заявки)",
                    ),
                ),
                (
                    "lookback_hours",
                    models.PositiveIntegerField(
                        blank=True,
                        help_text="Пусто — с конца прошлой загрузки. Например 48 — перезалить двое суток.",
                        null=True,
                        validators=[
                            django.core.validators.MinValueValidator(1),
                            django.core.validators.MaxValueValidator(720),
                        ],
                        verbose_name="Окно, часов",
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("queued", "в очереди"),
                            ("triggered", "отправлена в Airflow"),
                            ("running", "выполняется"),
                            ("success", "успешно"),
                            ("failed", "ошибка"),
                            ("cancelled", "отменена"),
                        ],
                        db_index=True,
                        default="queued",
                        max_length=16,
                        verbose_name="Статус",
                    ),
                ),
                (
                    "requested_at",
                    models.DateTimeField(auto_now_add=True, verbose_name="Создана"),
                ),
                (
                    "triggered_at",
                    models.DateTimeField(
                        blank=True, null=True, verbose_name="Отправлена"
                    ),
                ),
                (
                    "started_at",
                    models.DateTimeField(blank=True, null=True, verbose_name="Начата"),
                ),
                (
                    "finished_at",
                    models.DateTimeField(
                        blank=True, null=True, verbose_name="Завершена"
                    ),
                ),
                (
                    "airflow_dag_run_id",
                    models.CharField(
                        blank=True,
                        default="",
                        max_length=250,
                        verbose_name="Прогон Airflow",
                    ),
                ),
                (
                    "trigger_attempts",
                    models.PositiveSmallIntegerField(
                        default=0, verbose_name="Попыток отправки"
                    ),
                ),
                (
                    "message",
                    models.TextField(blank=True, default="", verbose_name="Результат"),
                ),
                (
                    "requested_by",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        to=settings.AUTH_USER_MODEL,
                        verbose_name="Кто запустил",
                    ),
                ),
                (
                    "profile",
                    models.ForeignKey(
                        blank=True,
                        null=True,
                        on_delete=django.db.models.deletion.SET_NULL,
                        related_name="run_requests",
                        to="control.searchprofile",
                        verbose_name="Поисковое задание",
                    ),
                ),
            ],
            options={
                "verbose_name": "Запуск",
                "verbose_name_plural": "Запуски",
                "db_table": "run_requests",
                "ordering": ["-id"],
            },
        ),
    ]
