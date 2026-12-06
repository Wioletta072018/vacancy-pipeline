with source as (

    select * from {{ source('adzuna', 'job_versions') }}

)

select
    country_code::text || '-' || job_id                             as vacancy_id,
    job_id,
    country_code::text                                              as country_code,
    payload_hash,
    load_id,
    loaded_at,

    {{ json_text('payload', 'title') }}                             as title_raw,
    {{ json_text('payload', 'description') }}                       as description_raw,
    {{ json_text('payload', 'company', 'display_name') }}           as employer_name_raw,
    {{ json_text('payload', 'location', 'display_name') }}          as location_name,
    {{ json_text('payload', 'location', 'area', '1') }}             as region_name,
    nullif(btrim(payload -> 'location' -> 'area' ->> -1), '')       as locality_name,
    {{ json_text('payload', 'category', 'tag') }}                   as category_tag,
    {{ json_text('payload', 'category', 'label') }}                 as category_label,
    {{ json_text('payload', 'contract_type') }}                     as contract_type_raw,
    {{ json_text('payload', 'contract_time') }}                     as contract_time_raw,
    {{ safe_numeric(json_text('payload', 'salary_min')) }}          as salary_min,
    {{ safe_numeric(json_text('payload', 'salary_max')) }}          as salary_max,
    coalesce(
        {{ json_text('payload', 'salary_is_predicted') }} in ('1', 'true'), false
    )                                                               as salary_is_predicted,
    {{ json_text('payload', 'created') }}                           as created_raw,
    {{ safe_timestamptz(json_text('payload', 'created')) }}         as published_at,
    {{ safe_numeric(json_text('payload', 'latitude')) }}            as latitude,
    {{ safe_numeric(json_text('payload', 'longitude')) }}           as longitude,
    {{ json_text('payload', 'redirect_url') }}                      as redirect_url,
    {{ json_text('payload', 'adref') }}                             as adref

from source
