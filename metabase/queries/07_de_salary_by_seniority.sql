-- name: Data Engineer: медиана годовой зарплаты по уровням (валюта страны)
-- dashboard: market
-- display: table
-- size: 12x8
select
    country_name  as "Страна",
    currency_code as "Валюта",
    seniority     as "Уровень",
    vacancies_with_salary as "Вакансий с зарплатой",
    salary_median as "Медиана"
from marts.mart_salary_by_role
where role_family = 'Data Engineer'
    and vacancies_with_salary >= 5
order by country_name,
    array_position(array['Junior', 'Middle / не указан', 'Senior', 'Lead+'], seniority)
