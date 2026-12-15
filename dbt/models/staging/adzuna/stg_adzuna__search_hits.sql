select
    search_profile_id,
    country_code::text || '-' || job_id     as vacancy_id,
    first_seen_at,
    last_seen_at
from {{ source('adzuna', 'search_hits') }}
