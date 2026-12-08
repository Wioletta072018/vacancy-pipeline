from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import DatabaseError, connection, models, transaction
from django.db.models import Q

# Должны совпадать с vacancy_ingest.config.SUPPORTED_COUNTRIES и сидом dbt adzuna_countries
COUNTRY_CHOICES = [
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
]


def validate_postgres_regex(value: str) -> None:
    """Проверка самим Postgres: синтаксис ARE отличается от Python re."""
    try:
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("select '' ~* %s", [value])
    except DatabaseError as exc:
        message = str(exc).splitlines()[0]
        raise ValidationError(f"Postgres не принимает регулярное выражение: {message}") from None


class PipelineSettings(models.Model):
    """Одна строка (pk = 1)."""

    scheduler_enabled = models.BooleanField(
        "Планировщик включён",
        default=True,
        help_text="Выключите, чтобы остановить скрапинг по расписанию. "
        "Кнопка «Запустить сейчас» продолжит работать.",
    )
    daily_request_budget = models.PositiveIntegerField(
        "Лимит запросов к API в сутки",
        default=240,
        validators=[MinValueValidator(1), MaxValueValidator(100_000)],
        help_text="Общий на все задания, скользящие 24 часа. Бесплатный ключ Adzuna ≈ 250 в сутки.",
    )
    max_requests_per_run = models.PositiveIntegerField(
        "Максимум запросов на одну загрузку",
        default=80,
        validators=[MinValueValidator(1), MaxValueValidator(10_000)],
    )
    initial_lookback_days = models.PositiveSmallIntegerField(
        "Глубина первой загрузки, дней",
        default=7,
        validators=[MinValueValidator(1), MaxValueValidator(30)],
        help_text="Для нового задания: за сколько дней загрузить вакансии в первый раз.",
    )
    overlap_minutes = models.PositiveSmallIntegerField(
        "Нахлёст окна, минут",
        default=60,
        validators=[MaxValueValidator(1440)],
        help_text="Окно каждой загрузки начинается чуть раньше конца прошлого — "
        "страховка от задержки индексации. Дубли отсекает идемпотентная вставка.",
    )
    updated_at = models.DateTimeField("Изменено", auto_now=True)

    class Meta:
        db_table = "pipeline_settings"
        verbose_name = "Настройки пайплайна"
        verbose_name_plural = "Настройки пайплайна"

    def __str__(self) -> str:
        return "Настройки пайплайна"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls) -> PipelineSettings:
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class ScoringModel(models.Model):
    """score = Σ баллов правил + вес_зарплаты × min(1, зарплата / целевая)
    − штраф за оценку Adzuna + вес_свежести × 0,5^(возраст, дней / период полураспада).
    """

    name = models.CharField("Название", max_length=100, unique=True)
    description = models.TextField("Описание", blank=True)
    is_default = models.BooleanField(
        "По умолчанию",
        default=False,
        help_text="Используется заданиями, у которых модель не выбрана.",
    )
    salary_weight = models.DecimalField(
        "Вес зарплаты",
        max_digits=6,
        decimal_places=2,
        default=Decimal("30"),
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Сколько баллов даёт зарплата не ниже целевой (целевая задаётся в задании).",
    )
    freshness_weight = models.DecimalField(
        "Вес свежести",
        max_digits=6,
        decimal_places=2,
        default=Decimal("20"),
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    freshness_half_life_days = models.DecimalField(
        "Период полураспада свежести, дней",
        max_digits=5,
        decimal_places=1,
        default=Decimal("7"),
        validators=[MinValueValidator(Decimal("0.5")), MaxValueValidator(365)],
        help_text="Через столько дней баллы за свежесть уменьшаются вдвое.",
    )
    predicted_salary_penalty = models.DecimalField(
        "Штраф за оценочную зарплату",
        max_digits=6,
        decimal_places=2,
        default=Decimal("5"),
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Вычитается, если зарплату не указал работодатель, а оценил Adzuna.",
    )
    created_at = models.DateTimeField("Создано", auto_now_add=True)
    updated_at = models.DateTimeField("Изменено", auto_now=True)

    class Meta:
        db_table = "scoring_models"
        ordering = ["name"]
        verbose_name = "Модель скоринга"
        verbose_name_plural = "Модели скоринга"
        constraints = [
            models.UniqueConstraint(
                fields=["is_default"],
                condition=Q(is_default=True),
                name="scoring_models_one_default",
            )
        ]

    def __str__(self) -> str:
        return self.name + (" (по умолчанию)" if self.is_default else "")

    def validate_constraints(self, exclude=None):
        # единственную модель по умолчанию обеспечивает save()
        super().validate_constraints(exclude=set(exclude or ()) | {"is_default"})

    def save(self, *args, **kwargs):
        with transaction.atomic():
            if self.is_default:
                ScoringModel.objects.filter(is_default=True).exclude(pk=self.pk).update(
                    is_default=False
                )
            super().save(*args, **kwargs)


class ScoringRule(models.Model):
    FIELD_CHOICES = [
        ("title", "Название вакансии"),
        ("description", "Описание (фрагмент из выдачи Adzuna)"),
        ("employer", "Работодатель"),
        ("location", "Город / регион"),
        ("category", "Категория Adzuna"),
        ("contract_type", "Тип договора (permanent / contract)"),
        ("contract_time", "Занятость (full_time / part_time)"),
        ("seniority", "Уровень (Junior / Middle / Senior / Lead+)"),
        ("role_family", "Семейство роли (Data Engineer, Data Analyst…)"),
    ]
    MATCH_CHOICES = [
        ("contains", "содержит"),
        ("equals", "равно"),
        ("regex", "регулярное выражение"),
    ]

    scoring_model = models.ForeignKey(
        ScoringModel,
        on_delete=models.CASCADE,
        related_name="rules",
        verbose_name="Модель",
    )
    field = models.CharField("Поле", max_length=32, choices=FIELD_CHOICES)
    match_type = models.CharField(
        "Условие", max_length=16, choices=MATCH_CHOICES, default="contains"
    )
    value = models.CharField(
        "Значение",
        max_length=200,
        help_text="Без учёта регистра. Для регулярки — синтаксис Postgres.",
    )
    points = models.DecimalField(
        "Баллы",
        max_digits=6,
        decimal_places=2,
        validators=[MinValueValidator(-100), MaxValueValidator(100)],
        help_text="Отрицательные — штраф.",
    )
    enabled = models.BooleanField("Включено", default=True)
    position = models.PositiveSmallIntegerField("Порядок", default=0)

    class Meta:
        db_table = "scoring_rules"
        ordering = ["position", "id"]
        verbose_name = "Правило скоринга"
        verbose_name_plural = "Правила скоринга"

    def __str__(self) -> str:
        sign = "+" if self.points >= 0 else ""
        condition = f"{self.get_field_display()} {self.get_match_type_display()} «{self.value}»"
        return f"{condition}: {sign}{self.points}"

    def clean(self) -> None:
        self.value = (self.value or "").strip()
        if not self.value:
            raise ValidationError({"value": "Пустое значение"})
        if self.match_type == "regex":
            try:
                validate_postgres_regex(self.value)
            except ValidationError as exc:
                raise ValidationError({"value": exc.messages}) from None


class SearchProfile(models.Model):
    name = models.CharField("Название", max_length=120, unique=True)
    enabled = models.BooleanField(
        "Включено",
        default=True,
        help_text="Выключенное задание не запускается по расписанию.",
    )
    country = models.CharField("Страна", max_length=2, choices=COUNTRY_CHOICES)
    what = models.CharField(
        "Ключевые слова",
        max_length=200,
        help_text="Все слова должны встретиться в вакансии, например: data engineer",
    )
    what_exclude = models.CharField(
        "Исключить слова",
        max_length=200,
        blank=True,
        help_text="Например: intern junior",
    )
    location = models.CharField(
        "Город или регион", max_length=100, blank=True, help_text="Пусто — вся страна."
    )
    category = models.CharField(
        "Категория Adzuna",
        max_length=64,
        blank=True,
        default="it-jobs",
        help_text="Тег категории (it-jobs, engineering-jobs…). Пусто — все категории.",
    )
    interval_hours = models.PositiveSmallIntegerField(
        "Интервал скрапинга, часов",
        default=1,
        validators=[MinValueValidator(1), MaxValueValidator(168)],
        help_text="Как часто запускать: 1 — каждый час, 24 — раз в сутки.",
    )
    max_pages = models.PositiveSmallIntegerField(
        "Страниц за запуск",
        default=5,
        validators=[MinValueValidator(1), MaxValueValidator(100)],
        help_text="По 50 вакансий на странице. Ограничивает расход лимита API.",
    )
    scoring_model = models.ForeignKey(
        ScoringModel,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="profiles",
        verbose_name="Модель скоринга",
        help_text="Пусто — модель по умолчанию.",
    )
    salary_target = models.DecimalField(
        "Целевая зарплата в год",
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(1)],
        help_text="В валюте страны. Зарплата не ниже целевой даёт полный вес зарплаты в скоринге.",
    )
    created_at = models.DateTimeField("Создано", auto_now_add=True)
    updated_at = models.DateTimeField("Изменено", auto_now=True)

    class Meta:
        db_table = "search_profiles"
        ordering = ["name"]
        verbose_name = "Поисковое задание"
        verbose_name_plural = "Поисковые задания"

    def __str__(self) -> str:
        return self.name

    def clean(self) -> None:
        for name in ("name", "what", "what_exclude", "location", "category"):
            setattr(self, name, " ".join((getattr(self, name) or "").split()))
        if not self.what:
            raise ValidationError({"what": "Укажите хотя бы одно ключевое слово"})

    @property
    def interval(self) -> timedelta:
        return timedelta(hours=self.interval_hours)


class RunRequest(models.Model):
    """Outbox: заявка пишется в БД, затем отправляется в Airflow; неотправленную подберёт тик."""

    KIND_CHOICES = [("scrape", "Скрапинг"), ("rescore", "Пересчёт скоринга")]
    SCOPE_CHOICES = [("profile", "Одно задание"), ("all", "Все включённые задания")]
    STATUS_CHOICES = [
        ("queued", "в очереди"),
        ("triggered", "отправлена в Airflow"),
        ("running", "выполняется"),
        ("success", "успешно"),
        ("failed", "ошибка"),
        ("cancelled", "отменена"),
    ]
    ACTIVE = ("queued", "triggered", "running")

    kind = models.CharField("Что сделать", max_length=16, choices=KIND_CHOICES, default="scrape")
    scope = models.CharField("Охват", max_length=16, choices=SCOPE_CHOICES, default="profile")
    profile = models.ForeignKey(
        SearchProfile,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="run_requests",
        verbose_name="Поисковое задание",
    )
    profile_name = models.CharField("Задание (на момент заявки)", max_length=120, blank=True)
    lookback_hours = models.PositiveIntegerField(
        "Окно, часов",
        null=True,
        blank=True,
        validators=[MinValueValidator(1), MaxValueValidator(24 * 30)],
        help_text="Пусто — с конца прошлой загрузки. Например 48 — перезалить двое суток.",
    )
    status = models.CharField(
        "Статус", max_length=16, choices=STATUS_CHOICES, default="queued", db_index=True
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Кто запустил",
    )
    requested_at = models.DateTimeField("Создана", auto_now_add=True)
    triggered_at = models.DateTimeField("Отправлена", null=True, blank=True)
    started_at = models.DateTimeField("Начата", null=True, blank=True)
    finished_at = models.DateTimeField("Завершена", null=True, blank=True)
    airflow_dag_run_id = models.CharField("Прогон Airflow", max_length=250, blank=True, default="")
    trigger_attempts = models.PositiveSmallIntegerField("Попыток отправки", default=0)
    message = models.TextField("Результат", blank=True, default="")

    class Meta:
        db_table = "run_requests"
        ordering = ["-id"]
        verbose_name = "Запуск"
        verbose_name_plural = "Запуски"

    def __str__(self) -> str:
        target = self.profile_name or ("все задания" if self.scope == "all" else "—")
        return f"#{self.pk} {self.get_kind_display()}: {target}"

    def clean(self) -> None:
        if self.kind == "scrape" and self.scope == "profile" and not self.profile_id:
            raise ValidationError({"profile": "Выберите задание или охват «все задания»"})

    @property
    def is_active(self) -> bool:
        return self.status in self.ACTIVE


class HiddenVacancy(models.Model):
    vacancy_id = models.CharField("Вакансия", max_length=64, unique=True)
    job_title = models.CharField("Название", max_length=300, blank=True)
    reason = models.CharField("Причина", max_length=200, blank=True)
    hidden_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Кто скрыл",
    )
    hidden_at = models.DateTimeField("Когда", auto_now_add=True)

    class Meta:
        db_table = "hidden_vacancies"
        ordering = ["-hidden_at"]
        verbose_name = "Скрытая вакансия"
        verbose_name_plural = "Скрытые вакансии"

    def __str__(self) -> str:
        return self.job_title or self.vacancy_id


# Только чтение: таблицы загрузчика (raw) и dbt (marts)


class LoadRun(models.Model):
    load_id = models.BigIntegerField("ID", primary_key=True)
    search_profile_id = models.BigIntegerField("Задание", null=True)
    run_request_id = models.BigIntegerField("Заявка", null=True)
    dag_run_id = models.TextField("Прогон Airflow", null=True)
    window_start = models.DateTimeField("Окно с")
    window_end = models.DateTimeField("Окно по")
    STATUS_CHOICES = [("running", "идёт"), ("success", "успешно"), ("failed", "ошибка")]

    status = models.TextField("Статус", choices=STATUS_CHOICES)
    started_at = models.DateTimeField("Начата")
    finished_at = models.DateTimeField("Завершена", null=True)
    requests = models.IntegerField("Запросов к API")
    pages = models.IntegerField("Страниц")
    fetched = models.IntegerField("Получено")
    inserted = models.IntegerField("Новых версий")
    skipped = models.IntegerField("Уже были")
    truncated = models.BooleanField("Окно покрыто частично")
    error = models.TextField("Ошибка", null=True)
    stop_reasons = models.TextField("Причины остановки", null=True)

    class Meta:
        managed = False
        db_table = 'raw"."load_runs'
        ordering = ["-load_id"]
        verbose_name = "Загрузка"
        verbose_name_plural = "Журнал загрузок"

    def __str__(self) -> str:
        return f"Загрузка #{self.load_id}"


class ScoredVacancy(models.Model):
    score_id = models.TextField(primary_key=True)
    search_profile_id = models.BigIntegerField("Задание")
    profile_name = models.TextField("Задание")
    scoring_model_name = models.TextField("Модель")
    vacancy_id = models.TextField("Вакансия")
    job_title = models.TextField("Название")
    employer_name = models.TextField("Работодатель", null=True)
    location_name = models.TextField("Где", null=True)
    country_code = models.TextField("Страна", choices=COUNTRY_CHOICES)
    seniority = models.TextField("Уровень", null=True)
    salary_from = models.DecimalField("Зарплата от", max_digits=14, decimal_places=2, null=True)
    salary_to = models.DecimalField("Зарплата до", max_digits=14, decimal_places=2, null=True)
    currency_code = models.TextField("Валюта", null=True)
    is_salary_predicted = models.BooleanField("Оценка Adzuna", null=True)
    is_salary_outlier = models.BooleanField("Выброс зарплаты", null=True)
    published_at = models.DateTimeField("Опубликована", null=True)
    vacancy_url = models.TextField("Ссылка", null=True)
    score = models.DecimalField("Скоринг", max_digits=8, decimal_places=2)
    rule_points = models.DecimalField("Правила", max_digits=8, decimal_places=2)
    salary_points = models.DecimalField("Зарплата", max_digits=8, decimal_places=2)
    freshness_points = models.DecimalField("Свежесть", max_digits=8, decimal_places=2)
    matched_rules = models.TextField("Сработавшие правила", null=True)
    rank_in_profile = models.IntegerField("Место")
    is_hidden = models.BooleanField("Скрыта")
    duplicates_in_group = models.IntegerField("Объявлений в группе дублей")
    scored_at = models.DateTimeField("Посчитано")

    class Meta:
        managed = False
        db_table = 'marts"."fct_vacancy_scores'
        ordering = ["search_profile_id", "rank_in_profile"]
        verbose_name = "Вакансия по скорингу"
        verbose_name_plural = "Вакансии по скорингу"

    def __str__(self) -> str:
        return self.job_title
