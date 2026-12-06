with latest as (

    select distinct on (vacancy_id)
        vacancy_id,
        country_code,
        published_at,
        job_title_key,
        employer_name_key,
        region_name,
        locality_name,
        contract_time
    from {{ ref('san_adzuna__job_versions') }}
    order by vacancy_id, loaded_at desc, payload_hash desc

),

keyed as (

    select
        latest.*,
        case
            when employer_name_key is null or job_title_key is null
                then md5('solo|' || vacancy_id)
            else {{ hash_of([
                'country_code', 'employer_name_key', 'job_title_key',
                'region_name', 'locality_name', 'contract_time',
            ]) }}
        end as dedup_key
    from latest

),

islands as (

    select
        keyed.*,
        case
            when published_at - lag(published_at) over w
                > interval '{{ var("dedup_window_days") }} days' then 1
            else 0
        end as starts_new_group
    from keyed
    window w as (partition by dedup_key order by published_at, vacancy_id)

),

numbered as (

    select
        islands.*,
        sum(starts_new_group) over (
            partition by dedup_key order by published_at, vacancy_id
            rows between unbounded preceding and current row
        ) as group_no
    from islands

),

grouped as (

    select
        numbered.*,
        first_value(vacancy_id) over (
            partition by dedup_key, group_no order by published_at, vacancy_id
        )                                                   as canonical_vacancy_id,
        count(*) over (partition by dedup_key, group_no)    as duplicates_in_group
    from numbered

)

select
    vacancy_id,
    dedup_key,
    md5(dedup_key || '|' || canonical_vacancy_id)           as duplicate_group_id,
    canonical_vacancy_id,
    vacancy_id = canonical_vacancy_id                       as is_canonical,
    duplicates_in_group::integer                            as duplicates_in_group

from grouped
