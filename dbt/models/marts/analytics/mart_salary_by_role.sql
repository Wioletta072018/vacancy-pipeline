with as_of as (

    select max(published_at) as as_of_ts from {{ ref('fct_vacancies') }}

),

active as (

    select fct.*
    from {{ ref('fct_vacancies') }} as fct
    cross join as_of
    where fct.published_at >= as_of.as_of_ts - interval '{{ var("active_window_days") }} days'
        and fct.is_canonical  -- кросс-пост одной вакансии не должен весить вдвое

),

quartiles as (

    select
        country_code,
        max(currency_code)                              as currency_code,
        role_family,
        seniority,
        count(*)                                        as vacancies_active,
        count(*) filter (where is_salary_reliable)      as vacancies_with_salary,
        percentile_cont(array[0.25, 0.5, 0.75]) within group (order by salary_mid)
            filter (where is_salary_reliable)           as q
    from active
    group by country_code, role_family, seniority

)

select
    quartiles.country_code,
    countries.country_name,
    quartiles.currency_code,
    quartiles.role_family,
    quartiles.seniority,
    quartiles.vacancies_active,
    quartiles.vacancies_with_salary,
    round(quartiles.q[1]::numeric, 0) as salary_p25,
    round(quartiles.q[2]::numeric, 0) as salary_median,
    round(quartiles.q[3]::numeric, 0) as salary_p75,
    as_of.as_of_ts::date              as as_of_date

from quartiles
cross join as_of
left join {{ ref('adzuna_countries') }} as countries using (country_code)
