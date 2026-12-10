-- name: Топ-15 работодателей по числу вакансий
-- dashboard: market
-- display: table
-- size: 12x8
select
    employer_name         as "Работодатель",
    country_name          as "Страна",
    vacancies_total       as "Вакансий",
    vacancies_with_salary as "С зарплатой",
    median_salary_mid     as "Медиана",
    currency_code         as "Валюта"
from marts.dim_employers
order by vacancies_total desc
limit 15
