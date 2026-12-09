-- name: Вакансии по ролям и странам
-- dashboard: market
-- display: bar
-- size: 12x8
-- viz: {"graph.dimensions": ["role_family", "country_name"], "graph.metrics": ["vacancies"], "stackable.stack_type": "stacked"}
select role_family, country_name, sum(vacancies_published) as vacancies
from marts.mart_vacancies_daily
group by role_family, country_name
order by vacancies desc
