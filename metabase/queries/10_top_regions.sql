-- name: Регионы: вакансии и медианная зарплата
-- dashboard: market
-- display: table
-- size: 12x8
select
    region_name       as "Регион",
    country_name      as "Страна",
    vacancies_total   as "Вакансий",
    median_salary_mid as "Медиана",
    currency_code     as "Валюта"
from marts.dim_regions
order by vacancies_total desc
limit 20
