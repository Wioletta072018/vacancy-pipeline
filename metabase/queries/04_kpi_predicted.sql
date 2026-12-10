-- name: Доля зарплат-оценок Adzuna, %
-- dashboard: market
-- display: scalar
-- size: 6x3
select round(100.0 * count(*) filter (where is_salary_predicted) / nullif(count(*) filter (where has_salary), 0), 1) as pct
from marts.fct_vacancies
where is_canonical
