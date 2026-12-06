with latest_versions as (

    select ranked.*
    from {{ ref('int_adzuna__job_versions_ranked') }} as ranked
    inner join {{ ref('san_adzuna__vacancy_duplicates') }} as duplicates
        on duplicates.vacancy_id = ranked.vacancy_id
    where ranked.version_rank_desc = 1
        and ranked.region_key is not null
        and duplicates.is_canonical  -- кросс-посты не раздувают счётчики

)

select
    region_key,
    country_code,
    max(country_name)                              as country_name,
    max(region_name)                               as region_name,
    max(currency_code)                             as currency_code,
    count(*)                                       as vacancies_total,
    count(*) filter (where is_salary_reliable)     as vacancies_with_salary,
    round((
        percentile_cont(0.5) within group (order by salary_mid)
            filter (where is_salary_reliable)
    )::numeric, 0)                                 as median_salary_mid,
    round(avg(latitude), 4)                        as latitude,
    round(avg(longitude), 4)                       as longitude

from latest_versions
group by region_key, country_code
