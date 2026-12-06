with latest_versions as (

    select ranked.*, duplicates.is_canonical
    from {{ ref('int_adzuna__job_versions_ranked') }} as ranked
    inner join {{ ref('san_adzuna__vacancy_duplicates') }} as duplicates
        on duplicates.vacancy_id = ranked.vacancy_id
    where ranked.version_rank_desc = 1
        and ranked.employer_key is not null

),

attributes as (

    select distinct on (employer_key)
        employer_key,
        employer_name,
        country_code,
        country_name,
        currency_code
    from latest_versions
    -- название — как у канонической вакансии, а не у кросс-поста с другой юрформой
    order by employer_key, is_canonical desc, published_at desc nulls last, last_loaded_at desc

),

stats as (

    -- статистика только по каноническим вакансиям: кросс-посты не раздувают счётчики
    select
        employer_key,
        count(*)                                       as vacancies_total,
        count(*) filter (where is_salary_reliable)     as vacancies_with_salary,
        percentile_cont(0.5) within group (order by salary_mid)
            filter (where is_salary_reliable)          as median_salary_mid,
        min(published_date)                            as first_published_date,
        max(published_at)                              as last_published_at
    from latest_versions
    where is_canonical
    group by employer_key

)

select
    attributes.employer_key,
    attributes.employer_name,
    attributes.country_code,
    attributes.country_name,
    attributes.currency_code,
    stats.vacancies_total,
    stats.vacancies_with_salary,
    round(stats.median_salary_mid::numeric, 0) as median_salary_mid,
    stats.first_published_date,
    stats.last_published_at

from attributes
inner join stats using (employer_key)
