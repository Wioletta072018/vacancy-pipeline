import pytest
import yaml

from control.config_io import ConfigError, export_config, import_config, parse
from control.models import PipelineSettings, ScoringModel, ScoringRule, SearchProfile

pytestmark = pytest.mark.django_db


def test_repo_config_imports_and_is_idempotent(config_text):
    data = parse(config_text)
    first = import_config(data)
    assert SearchProfile.objects.count() == 4
    assert ScoringModel.objects.get(is_default=True).name == "Data Engineer"
    assert ScoringRule.objects.filter(scoring_model__name="Data Engineer").count() == 11
    uk = SearchProfile.objects.get(country="gb")
    assert uk.interval_hours == 1 and uk.scoring_model.name == "Data Engineer"
    assert SearchProfile.objects.get(country="de").location == "Berlin"
    assert len(first.created) == 6

    second = import_config(data)
    assert second.created == [] and SearchProfile.objects.count() == 4
    assert ScoringRule.objects.count() == 16  # правила заменены, а не задублированы


def test_export_roundtrip(config_text):
    import_config(parse(config_text))
    exported = export_config()
    text = yaml.safe_dump(exported, allow_unicode=True)
    SearchProfile.objects.all().delete()
    import_config(parse(text))
    assert export_config() == exported


def test_dry_run_changes_nothing(config_text):
    result = import_config(parse(config_text), dry_run=True)
    assert result.dry_run and len(result.created) == 6
    assert SearchProfile.objects.count() == 0 and ScoringModel.objects.count() == 0


def test_prune_removes_missing(config_text):
    data = parse(config_text)
    import_config(data)
    data["search_profiles"] = data["search_profiles"][:1]
    data["scoring_models"] = data["scoring_models"][:1]
    result = import_config(data, prune=True)
    assert list(SearchProfile.objects.values_list("country", flat=True)) == ["gb"]
    assert list(ScoringModel.objects.values_list("name", flat=True)) == ["Data Engineer"]
    assert len(result.deleted) == 4


def test_settings_section_updates_singleton(config_text):
    data = parse(config_text)
    data["settings"]["daily_request_budget"] = 100
    import_config(data)
    assert PipelineSettings.load().daily_request_budget == 100


@pytest.mark.parametrize(
    ("patch", "error"),
    [
        (lambda d: d["search_profiles"][0].update(country="xx"), "country"),
        (lambda d: d["search_profiles"][0].update(scoring_model="Нет такой"), "неизвестная модель"),
        (lambda d: d["search_profiles"].append(dict(d["search_profiles"][0])), "Повторяется"),
        (lambda d: d["scoring_models"][1].update(default=True), "только одна"),
        (lambda d: d["search_profiles"][0].update(interval_hours=0), "interval_hours"),
        (lambda d: d.update(extra=1), "Additional properties"),
    ],
)
def test_invalid_config_is_rejected(config_text, patch, error):
    data = yaml.safe_load(config_text)
    patch(data)
    with pytest.raises(ConfigError, match=error):
        import_config(data)


def test_bad_postgres_regex_rolls_back_everything(config_text):
    data = parse(config_text)
    data["scoring_models"][0]["rules"].append(
        {"field": "title", "match": "regex", "value": "(unclosed", "points": 1}
    )
    with pytest.raises(ConfigError, match="регулярное выражение"):
        import_config(data)
    assert SearchProfile.objects.count() == 0  # транзакция откатилась целиком


def test_missing_keys_get_model_defaults_and_empty_category_roundtrips(config_text):
    data = parse(config_text)
    data["search_profiles"] = [{"name": "min", "country": "gb", "what": "data"}]
    data["search_profiles"].append({"name": "any", "country": "de", "what": "x", "category": ""})
    import_config(data)
    minimal = SearchProfile.objects.get(name="min")
    assert (minimal.interval_hours, minimal.max_pages, minimal.category) == (1, 5, "it-jobs")
    exported = export_config()
    SearchProfile.objects.all().delete()
    import_config(exported)
    assert SearchProfile.objects.get(name="any").category == ""  # «все категории» не потерялись


def test_yaml_aliases_are_rejected():
    text = "version: 1\nsearch_profiles:\n  - &p {name: a, country: gb, what: data}\n  - *p\n"
    with pytest.raises(ConfigError, match="alias"):
        parse(text)
