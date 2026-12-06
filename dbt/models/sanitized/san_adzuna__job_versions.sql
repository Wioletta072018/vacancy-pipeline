with valid as (

    select *
    from {{ ref('san_adzuna__job_versions_validated') }}
    where reject_reasons is null

),

sequenced as (

    select
        valid.*,
        lag(content_hash) over w                    as prev_content_hash,
        count(*) over (partition by vacancy_id)     as raw_versions_count
    from valid
    window w as (partition by vacancy_id order by loaded_at, payload_hash)

)

select
    vacancy_id,
    job_id,
    country_code,
    payload_hash,
    content_hash,
    load_id,
    loaded_at,
    published_at,
    published_date,
    job_title,
    job_title_key,
    description,
    employer_name,
    employer_name_key,
    employer_key,
    region_name,
    locality_name,
    location_name,
    region_key,
    category_tag,
    category_label,
    contract_type,
    contract_time,
    salary_from,
    salary_to,
    salary_mid,
    has_salary,
    is_salary_predicted,
    is_salary_range_inverted,
    latitude,
    longitude,
    vacancy_url,
    dq_flags,
    raw_versions_count::integer as raw_versions_count

from sequenced
where prev_content_hash is distinct from content_hash
