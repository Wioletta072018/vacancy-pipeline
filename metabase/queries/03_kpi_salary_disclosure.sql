-- name: Доля вакансий с зарплатой из объявления, %
-- dashboard: market
-- display: scalar
-- size: 6x3
select round(100.0 * count(*) filter (where is_salary_reliable) / nullif(count(*), 0), 1) as pct
from marts.fct_vacancies
where is_canonical
