from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("control", "0002_grants_and_defaults"),
    ]

    operations = [
        migrations.AlterField(
            model_name="scoringrule",
            name="field",
            field=models.CharField(
                choices=[
                    ("title", "Название вакансии"),
                    ("description", "Описание (фрагмент из выдачи Adzuna)"),
                    ("employer", "Работодатель"),
                    ("location", "Город / регион"),
                    ("category", "Категория Adzuna"),
                    ("contract_type", "Тип договора (permanent / contract)"),
                    ("contract_time", "Занятость (full_time / part_time)"),
                    ("seniority", "Уровень (Junior / Middle / Senior / Lead+)"),
                    ("role_family", "Семейство роли (Data Engineer, Data Analyst…)"),
                ],
                max_length=32,
                verbose_name="Поле",
            ),
        ),
    ]
