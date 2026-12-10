-- name: Топ-30 вакансий по скорингу
-- dashboard: scoring
-- display: table
-- size: 24x10
select
    profile_name          as "Задание",
    rank_in_profile       as "Место",
    score                 as "Балл",
    job_title             as "Вакансия",
    employer_name         as "Работодатель",
    location_name         as "Где",
    case when salary_from is not null
         then salary_from::bigint || '–' || coalesce(salary_to, salary_from)::bigint || ' ' || currency_code
              || case when is_salary_predicted then ' (оценка)' else '' end
    end                   as "Зарплата",
    published_at::date    as "Опубликована",
    matched_rules         as "Почему",
    vacancy_url           as "Ссылка"
from marts.fct_vacancy_scores
where not is_hidden
order by score desc, published_at desc
limit 30
