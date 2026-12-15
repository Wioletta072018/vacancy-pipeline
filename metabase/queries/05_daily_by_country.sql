-- name: Публикации по дням и странам
-- dashboard: market
-- display: line
-- size: 24x6
-- viz: {"graph.dimensions": ["published_date", "country_name"], "graph.metrics": ["vacancies_published"]}
select published_date, country_name, sum(vacancies_published) as vacancies_published
from marts.mart_vacancies_daily
where published_date >= current_date - 60
group by published_date, country_name
order by published_date
