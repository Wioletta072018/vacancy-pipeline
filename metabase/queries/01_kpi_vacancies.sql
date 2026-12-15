-- name: Уникальных вакансий (без кросс-постов)
-- dashboard: market
-- display: scalar
-- size: 6x3
select count(*) as vacancies
from marts.fct_vacancies
where is_canonical
