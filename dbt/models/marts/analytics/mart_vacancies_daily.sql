with vacancies as (

    select * from {{ ref('fct_vacancies') }}
    where published_date is not null

)

select
    vacancies.published_date,
    vacancies.country_code,
    countries.country_name,
    max(vacancies.currency_code)                                as currency_code,
    vacancies.role_family,
    count(*) filter (where vacancies.is_canonical)              as vacancies_published,
    count(*) filter (where not vacancies.is_canonical)          as duplicates_removed,
    count(*) filter (where vacancies.is_canonical and vacancies.is_salary_reliable)
                                                                as vacancies_with_salary,
    round(100.0 * count(*) filter (where vacancies.is_canonical and vacancies.is_salary_reliable)
        / nullif(count(*) filter (where vacancies.is_canonical), 0), 1)
                                                                as salary_disclosure_pct,
    round(100.0 * count(*) filter (where vacancies.is_canonical and vacancies.is_salary_predicted)
        / nullif(count(*) filter (where vacancies.is_canonical), 0), 1)
                                                                as salary_predicted_pct,
    round((
        percentile_cont(0.5) within group (order by vacancies.salary_mid)
            filter (where vacancies.is_canonical and vacancies.is_salary_reliable)
    )::numeric, 0)                                              as median_salary_mid

from vacancies
left join {{ ref('adzuna_countries') }} as countries using (country_code)
group by 1, 2, 3, 5
