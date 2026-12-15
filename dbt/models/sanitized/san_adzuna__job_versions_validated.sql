{{ config(materialized='view') }}

with staged as (

    select * from {{ ref('stg_adzuna__job_versions') }}

),

normalized as (

    select
        staged.*,
        {{ clean_text('staged.title_raw') }}                            as job_title,
        -- в выдаче Adzuna описание — обрезанный фрагмент; в content_hash не входит
        {{ clean_text('staged.description_raw') }}                      as description,
        {{ clean_text('staged.employer_name_raw') }}                    as employer_name,
        case
            when lower(staged.contract_type_raw) in ('permanent', 'contract')
                then lower(staged.contract_type_raw)
        end                                                             as contract_type,
        case
            when lower(staged.contract_time_raw) in ('full_time', 'part_time')
                then lower(staged.contract_time_raw)
        end                                                             as contract_time,
        -- только http(s): адрес показывается ссылкой в админке и Metabase
        case
            when staged.redirect_url ~* '^https?://[^\s]+$'
                then split_part(staged.redirect_url, '?', 1)
        end                                                             as vacancy_url,
        coalesce(
            staged.latitude between -90 and 90 and staged.longitude between -180 and 180, false
        )                                                               as has_valid_coordinates,
        -- 0 и меньше — зарплата не указана
        case when staged.salary_min > 0 then staged.salary_min end      as salary_min_clean,
        case when staged.salary_max > 0 then staged.salary_max end      as salary_max_clean,
        countries.country_code is not null                              as is_known_country

    from staged
    left join {{ ref('adzuna_countries') }} as countries
        on countries.country_code = staged.country_code

),

salary as (

    select
        normalized.*,
        case
            when salary_min_clean is not null and salary_max_clean is not null
                then least(salary_min_clean, salary_max_clean)
            else salary_min_clean
        end                                                             as salary_from,
        case
            when salary_min_clean is not null and salary_max_clean is not null
                then greatest(salary_min_clean, salary_max_clean)
            else salary_max_clean
        end                                                             as salary_to,
        coalesce(salary_min_clean > salary_max_clean, false)            as is_salary_range_inverted
    from normalized

),

final as (

    select
        salary.*,
        round(coalesce((salary_from + salary_to) / 2, salary_from, salary_to), 0) as salary_mid
    from salary

)

select
    vacancy_id,
    job_id,
    country_code,
    payload_hash,
    load_id,
    loaded_at,
    published_at,
    (published_at at time zone 'UTC')::date                             as published_date,

    job_title,
    {{ title_key('job_title') }}                                        as job_title_key,
    description,
    employer_name,
    {{ employer_key_text('employer_name') }}                            as employer_name_key,
    case
        when employer_name is not null
            then md5(country_code || '|' || {{ employer_key_text('employer_name') }})
    end                                                                 as employer_key,
    region_name,
    locality_name,
    location_name,
    case
        when region_name is not null then md5(country_code || '|' || region_name)
    end                                                                 as region_key,
    category_tag,
    category_label,
    contract_type,
    contract_time,

    salary_from,
    salary_to,
    salary_mid,
    salary_mid is not null                                              as has_salary,
    salary_mid is not null and salary_is_predicted                      as is_salary_predicted,
    is_salary_range_inverted,

    case when has_valid_coordinates then latitude end                   as latitude,
    case when has_valid_coordinates then longitude end                  as longitude,
    vacancy_url,

    -- без HTML-подсветки, трекинговых параметров и токенов
    {{ hash_of([
        'job_title', 'employer_name', 'region_name', 'locality_name', 'category_tag',
        'contract_type', 'contract_time', 'salary_from', 'salary_to',
        'salary_mid is not null and salary_is_predicted', 'published_at', 'vacancy_url',
    ]) }}                                                               as content_hash,

    nullif(concat_ws(',',
        case when job_title is null then 'missing_title' end,
        case when published_at is null then 'invalid_published_at' end,
        case
            when published_at > loaded_at + interval '{{ var("max_future_skew_hours") }} hours'
                then 'published_in_future'
        end,
        case when not is_known_country then 'unknown_country' end
    ), '')                                                              as reject_reasons,

    nullif(concat_ws(',',
        case when employer_name is null then 'missing_employer' end,
        case when region_name is null then 'missing_region' end,
        -- подсветка <strong> штатная, флагуется прочая разметка
        case when regexp_replace(title_raw, '</?strong>', '', 'gi') ~ '<[^>]+>' then 'html_in_title' end,
        case when is_salary_range_inverted then 'salary_range_inverted' end,
        case when redirect_url is not null and vacancy_url is null then 'invalid_url' end,
        case
            when (latitude is not null or longitude is not null) and not has_valid_coordinates
                then 'invalid_coordinates'
        end,
        case
            when contract_type_raw is not null and contract_type is null
                then 'unknown_contract_type'
        end,
        case
            when contract_time_raw is not null and contract_time is null
                then 'unknown_contract_time'
        end
    ), '')                                                              as dq_flags

from final
