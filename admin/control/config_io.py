from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any

import jsonschema
import yaml
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction

from .models import PipelineSettings, ScoringModel, ScoringRule, SearchProfile


class ConfigError(Exception):
    pass


def schema_path() -> Path:
    return Path(settings.PIPELINE_CONFIG_PATH).with_name("pipeline.schema.json")


def load_schema() -> dict:
    path = schema_path()
    if not path.exists():
        path = Path(settings.BASE_DIR).parent / "config" / "pipeline.schema.json"
    return json.loads(path.read_text(encoding="utf-8"))


def parse(text: str) -> dict:
    try:
        # якоря и ссылки не нужны конфигу, а вложенные ссылки раздувают разбор («YAML-бомба»)
        if any(isinstance(t, yaml.AliasToken) for t in yaml.scan(text)):
            raise ConfigError("Ссылки YAML (*alias) не поддерживаются")
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"Невалидный YAML: {exc}") from None
    validate(data)
    return data


def validate(data: Any) -> None:
    """JSON Schema и ссылки между разделами; модели из БД учитываются, если она доступна."""
    validator = jsonschema.Draft202012Validator(load_schema())
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
    if errors:
        lines = []
        for err in errors[:10]:
            where = "/".join(str(p) for p in err.absolute_path) or "(корень)"
            lines.append(f"{where}: {err.message}")
        raise ConfigError("Ошибки в конфигурации:\n" + "\n".join(lines))

    models = [m["name"] for m in data.get("scoring_models", [])]
    profiles = [p["name"] for p in data.get("search_profiles", [])]
    for kind, names in (("модель скоринга", models), ("поисковое задание", profiles)):
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ConfigError(f"Повторяется {kind}: {', '.join(dupes)}")
    if sum(1 for m in data.get("scoring_models", []) if m.get("default")) > 1:
        raise ConfigError("Моделью по умолчанию может быть только одна модель")
    known = (
        set(models) | set(ScoringModel.objects.values_list("name", flat=True))
        if _db_ok()
        else set(models)
    )
    for profile in data.get("search_profiles", []):
        ref = profile.get("scoring_model")
        if ref and ref not in known:
            raise ConfigError(f"Задание «{profile['name']}»: неизвестная модель скоринга «{ref}»")


def _db_ok() -> bool:
    from django.db import connection

    try:
        connection.ensure_connection()
        return "scoring_models" in connection.introspection.table_names()
    except Exception:  # noqa: BLE001 — офлайн-валидация (CI без БД)
        return False


@dataclass
class ImportResult:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    dry_run: bool = False

    def summary(self) -> str:
        parts = [
            f"добавлено {len(self.created)}",
            f"обновлено {len(self.updated)}",
            f"удалено {len(self.deleted)}",
        ]
        prefix = "Проверка (без изменений): " if self.dry_run else ""
        return prefix + ", ".join(parts)


class _DryRun(Exception):
    pass


def _num(value: Any) -> Decimal:
    return Decimal(str(value))


def import_config(data: dict, *, prune: bool = False, dry_run: bool = False) -> ImportResult:
    validate(data)
    result = ImportResult(dry_run=dry_run)
    try:
        with transaction.atomic():
            _apply(data, result, prune=prune)
            if dry_run:
                raise _DryRun
    except _DryRun:
        pass
    return result


def _apply(data: dict, result: ImportResult, *, prune: bool) -> None:
    if "settings" in data:
        obj = PipelineSettings.load()
        for key, value in data["settings"].items():
            setattr(obj, key, value)
        _full_clean(obj, "настройки")
        obj.save()
        result.updated.append("настройки")

    for item in data.get("scoring_models", []):
        model = ScoringModel.objects.filter(name=item["name"]).first()
        is_new = model is None
        model = model or ScoringModel(name=item["name"])
        model.description = item.get("description", "").strip()
        model.is_default = bool(item.get("default", False))
        for key in (
            "salary_weight",
            "freshness_weight",
            "freshness_half_life_days",
            "predicted_salary_penalty",
        ):
            if key in item:
                setattr(model, key, _num(item[key]))
        _full_clean(model, f"модель «{model.name}»")
        model.save()
        model.rules.all().delete()  # правила заменяются целиком
        for position, rule in enumerate(item.get("rules", []), start=1):
            obj = ScoringRule(
                scoring_model=model,
                field=rule["field"],
                match_type=rule.get("match", "contains"),
                value=rule["value"],
                points=_num(rule["points"]),
                enabled=rule.get("enabled", True),
                position=position,
            )
            _full_clean(obj, f"правило {position} модели «{model.name}»")
            obj.save()
        (result.created if is_new else result.updated).append(f"модель «{model.name}»")

    def default(field: str):
        return SearchProfile._meta.get_field(field).get_default()

    for item in data.get("search_profiles", []):
        profile = SearchProfile.objects.filter(name=item["name"]).first()
        is_new = profile is None
        profile = profile or SearchProfile(name=item["name"])
        profile.enabled = item.get("enabled", default("enabled"))
        profile.country = item["country"]
        profile.what = item["what"]
        profile.what_exclude = item.get("what_exclude", default("what_exclude"))
        profile.location = item.get("where", default("location"))
        profile.category = item.get("category", default("category"))
        profile.interval_hours = item.get("interval_hours", default("interval_hours"))
        profile.max_pages = item.get("max_pages", default("max_pages"))
        target = item.get("salary_target")
        profile.salary_target = _num(target) if target is not None else None
        ref = item.get("scoring_model")
        profile.scoring_model = ScoringModel.objects.get(name=ref) if ref else None
        _full_clean(profile, f"задание «{profile.name}»")
        profile.save()
        (result.created if is_new else result.updated).append(f"задание «{profile.name}»")

    if prune:
        keep_profiles = {p["name"] for p in data.get("search_profiles", [])}
        for profile in SearchProfile.objects.exclude(name__in=keep_profiles):
            result.deleted.append(f"задание «{profile.name}»")
            profile.delete()
        keep_models = {m["name"] for m in data.get("scoring_models", [])}
        for model in ScoringModel.objects.exclude(name__in=keep_models):
            if model.profiles.exists():
                raise ConfigError(f"Модель «{model.name}» нельзя удалить: на неё ссылаются задания")
            result.deleted.append(f"модель «{model.name}»")
            model.delete()


def _full_clean(obj, label: str) -> None:
    try:
        obj.full_clean()
    except ValidationError as exc:
        details = "; ".join(
            f"{name}: {' '.join(messages)}" for name, messages in exc.message_dict.items()
        )
        raise ConfigError(f"{label}: {details}") from None


def export_config() -> dict:
    s = PipelineSettings.load()
    data: dict[str, Any] = {
        "version": 1,
        "settings": {
            "scheduler_enabled": s.scheduler_enabled,
            "daily_request_budget": s.daily_request_budget,
            "max_requests_per_run": s.max_requests_per_run,
            "initial_lookback_days": s.initial_lookback_days,
            "overlap_minutes": s.overlap_minutes,
        },
        "scoring_models": [],
        "search_profiles": [],
    }
    for model in ScoringModel.objects.prefetch_related("rules").order_by("name"):
        item: dict[str, Any] = {"name": model.name}
        if model.is_default:
            item["default"] = True
        if model.description:
            item["description"] = model.description
        item.update(
            salary_weight=_plain(model.salary_weight),
            freshness_weight=_plain(model.freshness_weight),
            freshness_half_life_days=_plain(model.freshness_half_life_days),
            predicted_salary_penalty=_plain(model.predicted_salary_penalty),
            rules=[
                {
                    "field": r.field,
                    "match": r.match_type,
                    "value": r.value,
                    "points": _plain(r.points),
                    **({} if r.enabled else {"enabled": False}),
                }
                for r in model.rules.all()
            ],
        )
        data["scoring_models"].append(item)
    for p in SearchProfile.objects.select_related("scoring_model").order_by("name"):
        item = {"name": p.name}
        if not p.enabled:
            item["enabled"] = False
        item.update(country=p.country, what=p.what)
        if p.what_exclude:
            item["what_exclude"] = p.what_exclude
        if p.location:
            item["where"] = p.location
        item["category"] = p.category  # всегда: пустая категория отличается от умолчания
        item.update(interval_hours=p.interval_hours, max_pages=p.max_pages)
        if p.salary_target is not None:
            item["salary_target"] = _plain(p.salary_target)
        if p.scoring_model:
            item["scoring_model"] = p.scoring_model.name
        data["search_profiles"].append(item)
    validate(data)
    return data


def _plain(value: Decimal) -> int | float:
    return int(value) if value == value.to_integral_value() else float(value)


def dump_yaml(data: dict) -> str:
    header = "# yaml-language-server: $schema=./pipeline.schema.json\n# Выгружено из админки\n"
    return header + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=100)
