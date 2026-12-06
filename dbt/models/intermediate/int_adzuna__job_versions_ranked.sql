with versions as (

    select * from {{ ref('san_adzuna__job_versions') }}

),

enriched as (

    select
        versions.*,
        countries.country_name,
        countries.currency_code,
        coalesce(
            versions.salary_mid not between countries.salary_valid_min and countries.salary_valid_max,
            false
        )                                               as is_salary_outlier,
        coalesce(roles.role_family, 'Other')            as role_family,
        {{ seniority('versions.job_title') }}           as seniority

    from versions
    left join {{ ref('adzuna_countries') }} as countries
        on countries.country_code = versions.country_code
    left join lateral (
        select role_families.role_family
        from {{ ref('role_families') }} as role_families
        where versions.job_title ~* role_families.pattern
        order by role_families.priority
        limit 1
    ) as roles on true

)

select
    enriched.*,
    has_salary and not is_salary_predicted and not is_salary_outlier as is_salary_reliable,
    row_number() over w_desc  as version_rank_desc,
    row_number() over w_asc   as version_number,
    count(*) over w_all       as versions_count,
    min(loaded_at) over w_all as first_loaded_at,
    max(loaded_at) over w_all as last_loaded_at,
    lag(loaded_at) over w_asc           as prev_loaded_at,
    lag(salary_from) over w_asc         as prev_salary_from,
    lag(salary_to) over w_asc           as prev_salary_to,
    lag(salary_mid) over w_asc          as prev_salary_mid,
    lag(is_salary_predicted) over w_asc as prev_is_salary_predicted

from enriched
window
    w_all as (partition by vacancy_id),
    w_asc as (partition by vacancy_id order by loaded_at asc, payload_hash asc),
    w_desc as (partition by vacancy_id order by loaded_at desc, payload_hash desc)
