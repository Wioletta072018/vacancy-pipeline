-- name: Изменения зарплат в вакансиях по неделям
-- dashboard: market
-- display: bar
-- size: 24x6
-- viz: {"graph.dimensions": ["week", "change_type"], "graph.metrics": ["changes"], "stackable.stack_type": "stacked"}
select
    date_trunc('week', detected_at)::date as week,
    case change_type
        when 'increase' then 'Повышение'
        when 'decrease' then 'Снижение'
        when 'became_advertised' then 'Оценка → зарплата из объявления'
        else 'Другое'
    end as change_type,
    count(*) as changes
from marts.fct_vacancy_salary_changes
group by 1, 2
order by 1
