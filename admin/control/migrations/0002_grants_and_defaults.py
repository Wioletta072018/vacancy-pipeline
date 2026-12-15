from django.db import migrations

GRANTS = """
do $$
begin
    if exists (select 1 from pg_roles where rolname = 'loader') then
        grant select on search_profiles, pipeline_settings to loader;
        grant select, update on run_requests to loader;
    end if;
    if exists (select 1 from pg_roles where rolname = 'transformer') then
        grant select on search_profiles, scoring_models, scoring_rules, hidden_vacancies
            to transformer;
    end if;
end
$$;
"""

REVOKE = """
do $$
begin
    if exists (select 1 from pg_roles where rolname = 'loader') then
        revoke all on search_profiles, pipeline_settings, run_requests from loader;
    end if;
    if exists (select 1 from pg_roles where rolname = 'transformer') then
        revoke all on search_profiles, scoring_models, scoring_rules, hidden_vacancies
            from transformer;
    end if;
end
$$;
"""


def create_settings(apps, schema_editor):
    PipelineSettings = apps.get_model("control", "PipelineSettings")
    PipelineSettings.objects.get_or_create(pk=1)


class Migration(migrations.Migration):
    dependencies = [("control", "0001_initial")]

    operations = [
        migrations.RunSQL(GRANTS, REVOKE),
        migrations.RunPython(create_settings, migrations.RunPython.noop),
    ]
