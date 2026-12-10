-- name: Распределение баллов
-- dashboard: scoring
-- display: bar
-- size: 10x6
select
    (floor(score / 10) * 10)::int || '–' || (floor(score / 10) * 10 + 9)::int as "Балл",
    count(*)                                                               as "Вакансий"
from marts.fct_vacancy_scores
where not is_hidden
group by floor(score / 10)
order by floor(score / 10)
