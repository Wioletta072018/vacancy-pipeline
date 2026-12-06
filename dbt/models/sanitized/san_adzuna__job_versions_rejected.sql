select
    validated.vacancy_id,
    validated.job_id,
    validated.country_code,
    validated.payload_hash,
    validated.load_id,
    validated.loaded_at,
    validated.reject_reasons,
    validated.dq_flags,
    raw_versions.payload

from {{ ref('san_adzuna__job_versions_validated') }} as validated
inner join {{ source('adzuna', 'job_versions') }} as raw_versions
    on raw_versions.country_code = validated.country_code
    and raw_versions.job_id = validated.job_id
    and raw_versions.payload_hash = validated.payload_hash
where validated.reject_reasons is not null
