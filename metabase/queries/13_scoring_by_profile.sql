-- name: Поисковые задания: сколько найдено и средний балл
-- dashboard: scoring
-- display: table
-- size: 14x6
select
    profile_name                                        as "Задание",
    scoring_model_name                                  as "Модель",
    count(*) filter (where not is_hidden)               as "Вакансий",
    count(*) filter (where is_hidden)                   as "Скрыто",
    round(avg(score) filter (where not is_hidden), 1)   as "Средний балл",
    max(score)                                          as "Лучший балл",
    max(scored_at)                                      as "Посчитано"
from marts.fct_vacancy_scores
group by 1, 2
order by 1
