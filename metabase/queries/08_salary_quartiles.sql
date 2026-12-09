-- name: Зарплатные квартили: страна × роль × уровень
-- dashboard: market
-- display: table
-- size: 24x8
select
    country_name          as "Страна",
    currency_code         as "Валюта",
    role_family           as "Роль",
    seniority             as "Уровень",
    vacancies_active      as "Актуальных вакансий",
    vacancies_with_salary as "С зарплатой",
    salary_p25            as "P25",
    salary_median         as "Медиана",
    salary_p75            as "P75"
from marts.mart_salary_by_role
where vacancies_with_salary >= 5
order by country_name, role_family, salary_median
