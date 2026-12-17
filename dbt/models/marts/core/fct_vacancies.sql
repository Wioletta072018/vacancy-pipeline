-- depends_on: {{ ref('san_adzuna__job_versions') }}

{{
    config(
        materialized='incremental',
        unique_key='vacancy_id',
        incremental_strategy='delete+insert',
        on_schema_change='fail',
        indexes=[
            {'columns': ['vacancy_id'], 'unique': true},
            {'columns': ['published_date']},
            {'columns': ['country_code', 'role_family']},
            {'columns': ['employer_key']},
            {'columns': ['dedup_key']},
        ],
    )
}}

with

{% if is_incremental() %}
changed as (

    select vacancy_id
    from {{ ref('san_adzuna__job_versions') }}
    where loaded_at > (
        select coalesce(max(last_loaded_at), '-infinity'::timestamptz)
            - interval '{{ var("incremental_lookback_hours") }} hours'
        from {{ this }}
    )

),

affected_keys as (

    -- ключ мог смениться вместе с названием: берутся и новый, и прежний
    select dedup_key from {{ ref('san_adzuna__vacancy_duplicates') }}
    where vacancy_id in (select vacancy_id from changed)
    union
    select dedup_key from {{ this }}
    where vacancy_id in (select vacancy_id from changed)

),

affected as (

    select vacancy_id from changed
    union
    select vacancy_id from {{ ref('san_adzuna__vacancy_duplicates') }}
    where dedup_key in (select dedup_key from affected_keys)
    union
    select vacancy_id from {{ this }}
    where dedup_key in (select dedup_key from affected_keys)

),
{% endif %}

latest as (

    select
        ranked.*,
        duplicates.dedup_key,
        duplicates.duplicate_group_id,
        duplicates.canonical_vacancy_id,
        duplicates.is_canonical,
        duplicates.duplicates_in_group
    from {{ ref('int_adzuna__job_versions_ranked') }} as ranked
    inner join {{ ref('san_adzuna__vacancy_duplicates') }} as duplicates
        on duplicates.vacancy_id = ranked.vacancy_id
    where ranked.version_rank_desc = 1

    {% if is_incremental() %}
        and ranked.vacancy_id in (select vacancy_id from affected)
    {% endif %}

)

select
    vacancy_id::text                 as vacancy_id,
    job_id::text                     as job_id,
    country_code::text               as country_code,
    employer_key::text               as employer_key,
    region_key::text                 as region_key,
    job_title::text                  as job_title,
    role_family::text                as role_family,
    seniority::text                  as seniority,
    category_tag::text               as category_tag,
    category_label::text             as category_label,
    contract_type::text              as contract_type,
    contract_time::text              as contract_time,
    salary_from::numeric(14, 2)      as salary_from,
    salary_to::numeric(14, 2)        as salary_to,
    salary_mid::numeric(14, 2)       as salary_mid,
    currency_code::text              as currency_code,
    has_salary::boolean              as has_salary,
    is_salary_predicted::boolean     as is_salary_predicted,
    is_salary_outlier::boolean       as is_salary_outlier,
    is_salary_reliable::boolean      as is_salary_reliable,
    published_at::timestamptz        as published_at,
    published_date::date             as published_date,
    vacancy_url::text                as vacancy_url,
    dedup_key::text                  as dedup_key,
    duplicate_group_id::text         as duplicate_group_id,
    canonical_vacancy_id::text       as canonical_vacancy_id,
    is_canonical::boolean            as is_canonical,
    duplicates_in_group::integer     as duplicates_in_group,
    versions_count::integer          as versions_count,
    first_loaded_at::timestamptz     as first_loaded_at,
    last_loaded_at::timestamptz      as last_loaded_at,
    current_timestamp::timestamptz   as dbt_updated_at

from latest
