from __future__ import annotations

from datetime import timedelta

from django.conf import settings
from django.contrib import admin, messages
from django.db import DatabaseError, connection, transaction
from django.db.models import BooleanField, Count, Exists, OuterRef, Subquery, Value
from django.http import HttpResponse, HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_POST

from . import services
from .config_io import ConfigError, dump_yaml, export_config, import_config, parse
from .models import (
    COUNTRY_CHOICES,
    HiddenVacancy,
    LoadRun,
    PipelineSettings,
    RunRequest,
    ScoredVacancy,
    ScoringModel,
    ScoringRule,
    SearchProfile,
)
from .text import plural

LOAD_STATUS_LABELS = {"success": "успешно", "failed": "ошибка", "running": "идёт"}

STATUS_COLORS = {
    "queued": "#6d6d6d",
    "triggered": "#1565c0",
    "running": "#ef6c00",
    "success": "#2e7d32",
    "failed": "#c62828",
    "cancelled": "#6d6d6d",
}


MAX_LOOKBACK_HOURS = 24 * 30
MAX_YAML_BYTES = 1024 * 1024


def relation_exists(name: str) -> bool:
    """Таблиц raw/marts нет до первого прогона загрузчика и dbt."""
    try:
        with connection.cursor() as cursor:
            cursor.execute("select to_regclass(%s) is not null", [name])
            return bool(cursor.fetchone()[0])
    except DatabaseError:
        return False


STOP_REASONS = {
    "window_covered": "окно покрыто",
    "end_of_results": "выдача закончилась",
    "page_cap": "лимит страниц",
    "request_budget": "лимит запросов",
    "age_cap": "окно глубже лимита max_days_old",
}


def _stop_reasons(value: str | None) -> str:
    """gb:window_covered,de:page_cap → gb: окно покрыто; de: лимит страниц."""
    parts = []
    for item in (value or "").split(","):
        country, _, reason = item.partition(":")
        if reason:
            parts.append(f"{country}: {STOP_REASONS.get(reason, reason)}")
    return "; ".join(parts)


def _fmt_dt(value) -> str:
    return timezone.localtime(value).strftime("%d.%m %H:%M") if value else "—"


def _badge(status: str, label: str):
    return format_html(
        '<span style="color:#fff;background:{};padding:1px 7px;border-radius:9px;'
        'white-space:nowrap">{}</span>',
        STATUS_COLORS.get(status, "#6d6d6d"),
        label,
    )


def _report_submitted(modeladmin, request, run_requests: list[RunRequest]) -> None:
    sent = [r for r in run_requests if RunRequest.objects.get(pk=r.pk).status != "queued"]
    url = reverse("admin:control_runrequest_changelist")
    ids = ", ".join(f"#{r.pk}" for r in run_requests)
    one = len(run_requests) == 1
    if len(sent) == len(run_requests):
        modeladmin.message_user(
            request,
            format_html(
                '{} {} {} в Airflow. Ход — в разделе <a href="{}">«Запуски»</a>.',
                "Заявка" if one else "Заявки",
                ids,
                "отправлена" if one else "отправлены",
                url,
            ),
            messages.SUCCESS,
        )
    else:
        modeladmin.message_user(
            request,
            format_html(
                "{} {} {}, но Airflow сейчас недоступен: {} на ближайшем "
                'тике расписания (до {} мин). <a href="{}">«Запуски»</a>',
                "Заявка" if one else "Заявки",
                ids,
                "принята" if one else "приняты",
                "она выполнится" if one else "они выполнятся",
                settings.SCHEDULER_TICK_MINUTES,
                url,
            ),
            messages.WARNING,
        )


def _safe_url(url: str | None) -> str | None:
    """Ссылки из внешних данных: только http(s), без javascript: и прочих схем."""
    if url and url.lower().startswith(("https://", "http://")):
        return url
    return None


@admin.register(SearchProfile)
class SearchProfileAdmin(admin.ModelAdmin):
    change_form_template = "admin/control/searchprofile/change_form.html"
    list_display = (
        "name",
        "enabled",
        "interval_hours",
        "search",
        "scoring_model_label",
        "last_run",
        "next_run",
        "vacancies_link",
    )
    list_display_links = ("name",)
    list_editable = ("enabled", "interval_hours")
    list_filter = ("enabled", "country", "scoring_model")
    search_fields = ("name", "what", "location")
    actions = ("run_now", "enable", "disable", "download_yaml")
    readonly_fields = ("created_at", "updated_at", "recent_loads")
    fieldsets = (
        (None, {"fields": ("name", "enabled")}),
        (
            "Что искать",
            {"fields": ("country", "what", "what_exclude", "location", "category")},
        ),
        (
            "Расписание",
            {
                "fields": ("interval_hours", "max_pages"),
                "description": "Планировщик проверяет задания каждые "
                f"{settings.SCHEDULER_TICK_MINUTES} мин и запускает те, у которых прошёл интервал.",
            },
        ),
        ("Скоринг", {"fields": ("scoring_model", "salary_target")}),
        ("История", {"fields": ("recent_loads", "created_at", "updated_at")}),
    )

    def get_queryset(self, request):
        scheduler_on = PipelineSettings.load().scheduler_enabled
        qs = (
            super()
            .get_queryset(request)
            .select_related("scoring_model")
            .annotate(scheduler_on=Value(scheduler_on, output_field=BooleanField()))
        )
        if not relation_exists("raw.load_runs"):
            return qs
        runs = LoadRun.objects.filter(search_profile_id=OuterRef("pk"))
        return qs.annotate(
            last_success_end=Subquery(
                runs.filter(status="success").order_by("-window_end").values("window_end")[:1]
            ),
            last_success_at=Subquery(
                runs.filter(status="success").order_by("-finished_at").values("finished_at")[:1]
            ),
            last_failure_at=Subquery(
                runs.filter(status="failed").order_by("-finished_at").values("finished_at")[:1]
            ),
            last_status=Subquery(runs.order_by("-load_id").values("status")[:1]),
            last_started=Subquery(runs.order_by("-load_id").values("started_at")[:1]),
        )

    def get_changelist_form(self, request, **kwargs):
        form = super().get_changelist_form(request, **kwargs)
        form.base_fields["interval_hours"].widget.attrs["style"] = "width:4em"
        return form

    @admin.display(description="Что ищем", ordering="country")
    def search(self, obj):
        where = f", {obj.location}" if obj.location else ""
        exclude = f" (без: {obj.what_exclude})" if obj.what_exclude else ""
        return f"{obj.get_country_display()}{where}: «{obj.what}»{exclude}"

    @admin.display(description="Модель скоринга", ordering="scoring_model__name")
    def scoring_model_label(self, obj):
        return obj.scoring_model.name if obj.scoring_model else "по умолчанию"

    @admin.display(description="Последний запуск")
    def last_run(self, obj):
        status = getattr(obj, "last_status", None)
        if not status:
            return "ещё не было"
        labels = {"success": "✓", "failed": "✗ ошибка", "running": "… идёт"}
        return format_html(
            '<span style="color:{}">{} {}</span>',
            STATUS_COLORS.get(status, "#333"),
            labels.get(status, status),
            _fmt_dt(getattr(obj, "last_started", None)),
        )

    @admin.display(description="Следующий запуск")
    def next_run(self, obj):
        """Правила vacancy_ingest.planner.is_due: интервал от конца окна последней успешной
        загрузки, после ошибки — пауза min(интервал, 1 ч)."""
        if not obj.enabled:
            return "выключено"
        if not getattr(obj, "scheduler_on", True):
            return "планировщик выключен"
        moments = []
        last = getattr(obj, "last_success_end", None)
        if last is not None:
            moments.append(last + obj.interval)
        failed = getattr(obj, "last_failure_at", None)
        succeeded = getattr(obj, "last_success_at", None)
        if failed is not None and (succeeded is None or failed > succeeded):
            moments.append(failed + min(obj.interval, timedelta(hours=1)))
        due = max(moments) if moments else None
        if due is None or due <= timezone.now():
            return f"в течение {settings.SCHEDULER_TICK_MINUTES} мин"
        return f"≈ {_fmt_dt(due)}"

    @admin.display(description="Вакансии")
    def vacancies_link(self, obj):
        url = reverse("admin:control_scoredvacancy_changelist")
        return format_html('<a href="{}?profile={}">открыть</a>', url, obj.pk)

    @admin.display(description="Последние загрузки")
    def recent_loads(self, obj):
        if not obj.pk or not relation_exists("raw.load_runs"):
            return "—"
        runs = LoadRun.objects.filter(search_profile_id=obj.pk).order_by("-load_id")[:10]
        if not runs:
            return "ещё не было"
        rows = format_html_join(
            "",
            "<tr><td>#{}</td><td>{}</td><td>{} → {}</td><td>{}</td><td>{}</td><td>{}</td></tr>",
            (
                (
                    r.load_id,
                    _badge(r.status, LOAD_STATUS_LABELS.get(r.status, r.status)),
                    _fmt_dt(r.window_start),
                    _fmt_dt(r.window_end),
                    r.requests,
                    r.inserted,
                    (
                        r.error
                        or ("частично: " + _stop_reasons(r.stop_reasons) if r.truncated else "")
                    )[:160],
                )
                for r in runs
            ),
        )
        return format_html(
            "<table><tr><th>Загрузка</th><th>Статус</th><th>Окно</th><th>Запросов</th>"
            "<th>Новых версий</th><th>Примечание</th></tr>{}</table>",
            rows,
        )

    @admin.action(description="▶ Запустить сейчас", permissions=["change"])
    def run_now(self, request, queryset):
        created = [services.submit_run(profile=p, user=request.user) for p in queryset]
        _report_submitted(self, request, created)

    @admin.action(description="Включить", permissions=["change"])
    def enable(self, request, queryset):
        count = queryset.update(enabled=True, updated_at=timezone.now())
        self.message_user(request, f"Включено заданий: {count}")

    @admin.action(description="Выключить", permissions=["change"])
    def disable(self, request, queryset):
        count = queryset.update(enabled=False, updated_at=timezone.now())
        self.message_user(request, f"Выключено заданий: {count}")

    @admin.action(description="Скачать конфигурацию в YAML", permissions=["view"])
    def download_yaml(self, request, queryset):
        return _yaml_response()

    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path(
                "<int:pk>/run/",
                self.admin_site.admin_view(require_POST(self.run_view)),
                name="control_searchprofile_run",
            )
        ]
        return custom + urls

    def run_view(self, request, pk: int):
        profile = get_object_or_404(SearchProfile, pk=pk)
        if not self.has_change_permission(request, profile):
            messages.error(request, "Нет прав на запуск задания")
            return redirect("admin:control_searchprofile_change", pk)
        lookback = request.POST.get("lookback_hours", "").strip()
        lookback_hours = int(lookback) if lookback.isdigit() and int(lookback) > 0 else None
        if lookback_hours and lookback_hours > MAX_LOOKBACK_HOURS:
            messages.error(request, f"Окно не больше {MAX_LOOKBACK_HOURS} часов (30 дней)")
            return redirect("admin:control_searchprofile_change", pk)
        run_request = services.submit_run(
            profile=profile, lookback_hours=lookback_hours, user=request.user
        )
        _report_submitted(self, request, [run_request])
        return redirect("admin:control_runrequest_change", run_request.pk)


class ScoringRuleInline(admin.TabularInline):
    model = ScoringRule
    extra = 1
    fields = ("position", "field", "match_type", "value", "points", "enabled")


@admin.register(ScoringModel)
class ScoringModelAdmin(admin.ModelAdmin):
    inlines = (ScoringRuleInline,)
    list_display = ("name", "is_default", "rules_count", "profiles_count", "updated_at")
    actions = ("make_default", "rescore", "duplicate")
    fieldsets = (
        (None, {"fields": ("name", "is_default", "description")}),
        (
            "Веса",
            {
                "fields": (
                    "salary_weight",
                    "freshness_weight",
                    "freshness_half_life_days",
                    "predicted_salary_penalty",
                ),
                "description": "Итог = сумма баллов правил + вес зарплаты × min(1, зарплата / "
                "целевая) − штраф за оценочную зарплату + вес свежести × 0,5^(возраст / период).",
            },
        ),
    )

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .annotate(
                _rules=Count("rules", distinct=True),
                _profiles=Count("profiles", distinct=True),
            )
        )

    @admin.display(description="Правил", ordering="_rules")
    def rules_count(self, obj):
        return obj._rules

    @admin.display(description="Заданий", ordering="_profiles")
    def profiles_count(self, obj):
        return obj._profiles

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        if services.queue_rescore(request.user):
            self.message_user(request, "Скоринг будет пересчитан по новой модели — заявка создана.")

    def delete_model(self, request, obj):
        super().delete_model(request, obj)
        services.queue_rescore(request.user)

    def delete_queryset(self, request, queryset):
        super().delete_queryset(request, queryset)
        services.queue_rescore(request.user)

    @admin.action(description="Сделать моделью по умолчанию", permissions=["change"])
    def make_default(self, request, queryset):
        if queryset.count() != 1:
            self.message_user(request, "Выберите одну модель", messages.ERROR)
            return
        model = queryset.first()
        model.is_default = True
        model.save()
        services.queue_rescore(request.user)
        self.message_user(request, f"«{model.name}» — модель по умолчанию, скоринг пересчитается")

    @admin.action(description="Пересчитать скоринг сейчас", permissions=["change"])
    def rescore(self, request, queryset):
        run_request = services.queue_rescore(request.user)
        if run_request is None:
            self.message_user(request, "Пересчёт уже в очереди")
        else:
            _report_submitted(self, request, [run_request])

    @admin.action(description="Скопировать", permissions=["add"])
    def duplicate(self, request, queryset):
        for model in queryset:
            rules = list(model.rules.all())
            model.pk = None
            model.name = f"{model.name} (копия {timezone.now():%H%M%S})"[:100]
            model.is_default = False
            model.save()
            for rule in rules:
                rule.pk = None
                rule.scoring_model = model
                rule.save()
        self.message_user(request, f"Скопировано моделей: {queryset.count()}")


@admin.register(RunRequest)
class RunRequestAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "kind",
        "target",
        "status_badge",
        "requested_by",
        "requested_at",
        "duration",
        "short_message",
        "airflow_link",
    )
    list_filter = ("status", "kind")
    search_fields = ("profile_name", "message", "airflow_dag_run_id")
    actions = ("cancel", "resubmit")
    date_hierarchy = "requested_at"

    def get_fields(self, request, obj=None):
        if obj is None:
            return ("kind", "scope", "profile", "lookback_hours")
        return (
            "kind",
            "scope",
            "profile",
            "profile_name",
            "lookback_hours",
            "status_badge",
            "message",
            "requested_by",
            "requested_at",
            "triggered_at",
            "started_at",
            "finished_at",
            "trigger_attempts",
            "airflow_link",
        )

    def get_readonly_fields(self, request, obj=None):
        return () if obj is None else self.get_fields(request, obj)

    def has_change_permission(self, request, obj=None):
        return False if obj is not None else super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser

    def change_view(self, request, object_id, form_url="", extra_context=None):
        # страница только для чтения; пока заявка в работе, обновляется сама
        obj = self.get_object(request, object_id)
        extra_context = extra_context or {}
        if obj is not None and obj.is_active:
            extra_context["auto_refresh_seconds"] = 5
        return super().change_view(request, object_id, form_url, extra_context)

    def save_model(self, request, obj, form, change):
        obj.requested_by = request.user
        obj.profile_name = obj.profile.name if obj.profile else ""
        super().save_model(request, obj, form, change)
        transaction.on_commit(lambda: services.trigger(obj.pk))

    def response_add(self, request, obj, post_url_continue=None):
        # отправка в Airflow идёт после коммита (on_commit): её итог покажет страница заявки
        self.message_user(
            request,
            f"Заявка #{obj.pk} принята. Статус и результат — на этой странице.",
            messages.SUCCESS,
        )
        return HttpResponseRedirect(reverse("admin:control_runrequest_change", args=[obj.pk]))

    @admin.display(description="Цель")
    def target(self, obj):
        if obj.kind == "rescore":
            return "все задания"
        return obj.profile_name or ("все включённые задания" if obj.scope == "all" else "—")

    @admin.display(description="Статус", ordering="status")
    def status_badge(self, obj):
        return _badge(obj.status, obj.get_status_display())

    @admin.display(description="Длительность")
    def duration(self, obj):
        if not obj.started_at:
            return "—"
        seconds = int(((obj.finished_at or timezone.now()) - obj.started_at).total_seconds())
        return f"{seconds // 60} мин {seconds % 60} с"

    @admin.display(description="Результат")
    def short_message(self, obj):
        return (obj.message or "")[:140]

    @admin.display(description="Airflow")
    def airflow_link(self, obj):
        if not obj.airflow_dag_run_id:
            return "—"
        base = f"{settings.AIRFLOW_UI_URL}/dags/{settings.AIRFLOW_DAG_ID}/runs"
        url = f"{base}/{obj.airflow_dag_run_id}"
        return format_html('<a href="{}" target="_blank" rel="noopener">прогон</a>', url)

    @admin.action(description="Отменить (если ещё не начались)", permissions=["add"])
    def cancel(self, request, queryset):
        cancelled = sum(services.cancel(r) for r in queryset)
        self.message_user(request, f"Отменено заявок: {cancelled}")

    @admin.action(description="Повторить", permissions=["add"])
    def resubmit(self, request, queryset):
        created = [
            services.submit_run(
                kind=r.kind,
                scope=r.scope,
                profile=r.profile,
                lookback_hours=r.lookback_hours,
                user=request.user,
            )
            for r in queryset
            if r.kind == "rescore" or r.scope == "all" or r.profile
        ]
        if created:
            _report_submitted(self, request, created)


def _yaml_response() -> HttpResponse:
    response = HttpResponse(dump_yaml(export_config()), content_type="application/x-yaml")
    stamp = timezone.now().strftime("%Y%m%d-%H%M")
    response["Content-Disposition"] = f'attachment; filename="pipeline-{stamp}.yaml"'
    return response


@admin.register(PipelineSettings)
class PipelineSettingsAdmin(admin.ModelAdmin):
    change_form_template = "admin/control/pipelinesettings/change_form.html"
    fields = (
        "scheduler_enabled",
        "daily_request_budget",
        "max_requests_per_run",
        "initial_lookback_days",
        "overlap_minutes",
        "updated_at",
    )
    readonly_fields = ("updated_at",)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        obj = PipelineSettings.load()
        return redirect("admin:control_pipelinesettings_change", obj.pk)

    def get_urls(self):
        custom = [
            path(
                "yaml/export/",
                self.admin_site.admin_view(self.export_view),
                name="control_config_export",
            ),
            path(
                "yaml/import/",
                self.admin_site.admin_view(self.import_view),
                name="control_config_import",
            ),
        ]
        return custom + super().get_urls()

    def export_view(self, request):
        if not self.has_view_permission(request):
            return redirect("admin:index")
        return _yaml_response()

    def import_view(self, request):
        needed = [
            f"control.{action}_{model}"
            for model in ("searchprofile", "scoringmodel", "scoringrule")
            for action in ("add", "change")
        ]
        if request.method == "POST" and request.POST.get("prune"):
            needed += ["control.delete_searchprofile", "control.delete_scoringmodel"]
        can_import = request.user.has_perms(needed)
        if not can_import:
            messages.error(request, "Нет прав на загрузку конфигурации")
            return redirect("admin:index")
        context = {
            **self.admin_site.each_context(request),
            "title": "Загрузка конфигурации из YAML",
            "opts": self.model._meta,
        }
        if request.method == "POST":
            upload = request.FILES.get("config")
            if upload is None:
                messages.error(request, "Выберите файл")
            elif upload.size > MAX_YAML_BYTES:
                context["error"] = "Файл больше 1 МБ — это не похоже на конфигурацию пайплайна"
            else:
                try:
                    result = import_config(
                        parse(upload.read().decode("utf-8")),
                        prune=bool(request.POST.get("prune")),
                        dry_run=bool(request.POST.get("dry_run")),
                    )
                except (ConfigError, UnicodeDecodeError) as exc:
                    context["error"] = str(exc)
                else:
                    context["result"] = result
                    if not result.dry_run:
                        services.queue_rescore(request.user)
        return TemplateResponse(request, "admin/control/pipelinesettings/import.html", context)


@admin.register(LoadRun)
class LoadRunAdmin(admin.ModelAdmin):
    list_display = (
        "load_id",
        "profile",
        "status_badge",
        "window",
        "requests",
        "fetched",
        "inserted",
        "coverage",
        "note",
    )
    list_filter = ("status", "truncated")
    search_fields = ("dag_run_id",)
    list_per_page = 50

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        name = SearchProfile.objects.filter(pk=OuterRef("search_profile_id")).values("name")[:1]
        return super().get_queryset(request).annotate(profile_name=Subquery(name))

    def changelist_view(self, request, extra_context=None):
        if not relation_exists("raw.load_runs"):
            messages.info(request, "Загрузок ещё не было.")
            return redirect("admin:index")
        return super().changelist_view(request, extra_context)

    @admin.display(description="Задание")
    def profile(self, obj):
        if obj.search_profile_id is None:
            return "разовая (CLI)"
        return obj.profile_name or f"#{obj.search_profile_id} (удалено)"

    @admin.display(description="Статус", ordering="status")
    def status_badge(self, obj):
        return _badge(obj.status, LOAD_STATUS_LABELS.get(obj.status, obj.status))

    @admin.display(description="Окно")
    def window(self, obj):
        return f"{_fmt_dt(obj.window_start)} → {_fmt_dt(obj.window_end)}"

    @admin.display(description="Покрытие окна", ordering="truncated")
    def coverage(self, obj):
        if obj.status != "success":
            return "—"
        if obj.truncated:
            return format_html('<span style="color:#ef6c00">частично</span>')
        return "полностью"

    @admin.display(description="Примечание")
    def note(self, obj):
        return (obj.error or _stop_reasons(obj.stop_reasons))[:200]


class ProfileFilter(admin.SimpleListFilter):
    title = "Поисковое задание"
    parameter_name = "profile"

    def lookups(self, request, model_admin):
        return [(str(pk), name) for pk, name in SearchProfile.objects.values_list("id", "name")]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(search_profile_id=self.value())
        return queryset


class CountryFilter(admin.SimpleListFilter):
    """Только страны, по которым есть вакансии."""

    title = "Страна"
    parameter_name = "country"

    def lookups(self, request, model_admin):
        names = dict(COUNTRY_CHOICES)
        present = model_admin.model.objects.values_list("country_code", flat=True).distinct()
        return sorted(((code, names.get(code, code)) for code in present), key=lambda x: x[1])

    def queryset(self, request, queryset):
        return queryset.filter(country_code=self.value()) if self.value() else queryset


class HiddenFilter(admin.SimpleListFilter):
    title = "Видимость"
    parameter_name = "hidden"

    def lookups(self, request, model_admin):
        return [("no", "только видимые"), ("yes", "только скрытые")]

    def queryset(self, request, queryset):
        if self.value() == "no":
            return queryset.filter(hidden_now=False)
        if self.value() == "yes":
            return queryset.filter(hidden_now=True)
        return queryset


@admin.register(ScoredVacancy)
class ScoredVacancyAdmin(admin.ModelAdmin):
    list_display = (
        "rank_in_profile",
        "score_bar",
        "title_link",
        "employer_name",
        "location_name",
        "salary",
        "published_at",
        "profile_name",
        "rules",
        "hidden_flag",
    )
    list_display_links = None
    list_filter = (ProfileFilter, HiddenFilter, CountryFilter, "seniority")
    search_fields = ("job_title", "employer_name", "location_name")
    ordering = ("search_profile_id", "rank_in_profile")
    actions = ("hide", "unhide")
    list_per_page = 50

    def get_queryset(self, request):
        hidden = HiddenVacancy.objects.filter(vacancy_id=OuterRef("vacancy_id"))
        return super().get_queryset(request).annotate(hidden_now=Exists(hidden))

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_hide_permission(self, request):
        return request.user.has_perm("control.add_hiddenvacancy")

    def has_unhide_permission(self, request):
        return request.user.has_perm("control.delete_hiddenvacancy")

    def changelist_view(self, request, extra_context=None):
        if not relation_exists("marts.fct_vacancy_scores"):
            messages.info(
                request,
                "Скоринг ещё не посчитан: добавьте поисковое задание и нажмите «Запустить сейчас».",
            )
            return redirect("admin:control_searchprofile_changelist")
        return super().changelist_view(request, extra_context)

    @admin.display(description="Скоринг", ordering="score")
    def score_bar(self, obj):
        width = max(0, min(100, int(obj.score)))
        tip = (
            f"правила {obj.rule_points} · зарплата {obj.salary_points} · "
            f"свежесть {obj.freshness_points}"
        )
        return format_html(
            '<div title="{}" style="white-space:nowrap"><b>{}</b> '
            '<span style="display:inline-block;width:{}px;height:8px;'
            'background:#79aec8"></span></div>',
            tip,
            obj.score,
            width,
        )

    @admin.display(description="Вакансия", ordering="job_title")
    def title_link(self, obj):
        copies = obj.duplicates_in_group - 1
        dupes = f" (+{plural(copies, 'дубль', 'дубля', 'дублей')})" if copies > 0 else ""
        url = _safe_url(obj.vacancy_url)
        if url:
            return format_html(
                '<a href="{}" target="_blank" rel="noopener noreferrer">{}</a>{}',
                url,
                obj.job_title,
                dupes,
            )
        return f"{obj.job_title}{dupes}"

    @admin.display(description="Зарплата")
    def salary(self, obj):
        if obj.salary_from is None and obj.salary_to is None:
            return "—"
        low, high = obj.salary_from or obj.salary_to, obj.salary_to or obj.salary_from
        amount = f"{int(low):,}" if low == high else f"{int(low):,}–{int(high):,}"
        text = f"{amount} {obj.currency_code or ''}".replace(",", "\u00a0").strip()
        if obj.is_salary_outlier:
            return f"{text} (выброс — не учтена)"
        return text + (" (оценка)" if obj.is_salary_predicted else "")

    @admin.display(description="Почему такой балл")
    def rules(self, obj):
        items = [r for r in (obj.matched_rules or "").split("; ") if r]
        extra = [f"зарплата +{obj.salary_points}"] if obj.salary_points else []
        extra.append(f"свежесть +{obj.freshness_points}")
        lines = items[:3] + ([f"…ещё правил: {len(items) - 3}"] if len(items) > 3 else [])
        return format_html(
            '<span title="{}">{}</span>',
            "; ".join(items + extra),
            format_html_join(mark_safe("<br>"), "{}", ((line,) for line in lines + extra)),
        )

    @admin.display(description="Скрыта", boolean=True, ordering="hidden_now")
    def hidden_flag(self, obj):
        return obj.hidden_now

    @admin.action(description="Скрыть из скоринга", permissions=["hide"])
    def hide(self, request, queryset):
        count = services.hide_vacancies(
            list(queryset.values_list("vacancy_id", "job_title").distinct()),
            user=request.user,
        )
        services.queue_rescore(request.user)
        self.message_user(request, f"Скрыто вакансий: {count}. Скоринг пересчитается.")

    @admin.action(description="Вернуть в скоринг", permissions=["unhide"])
    def unhide(self, request, queryset):
        ids = list(queryset.values_list("vacancy_id", flat=True))
        count, _ = HiddenVacancy.objects.filter(vacancy_id__in=ids).delete()
        services.queue_rescore(request.user)
        self.message_user(request, f"Возвращено вакансий: {count}. Скоринг пересчитается.")


@admin.register(HiddenVacancy)
class HiddenVacancyAdmin(admin.ModelAdmin):
    list_display = ("vacancy_id", "job_title", "reason", "hidden_by", "hidden_at")
    search_fields = ("vacancy_id", "job_title", "reason")
    readonly_fields = ("hidden_by", "hidden_at")

    def save_model(self, request, obj, form, change):
        if not change:
            obj.hidden_by = request.user
        super().save_model(request, obj, form, change)
        services.queue_rescore(request.user)

    def delete_model(self, request, obj):
        super().delete_model(request, obj)
        services.queue_rescore(request.user)

    def delete_queryset(self, request, queryset):
        super().delete_queryset(request, queryset)
        services.queue_rescore(request.user)
