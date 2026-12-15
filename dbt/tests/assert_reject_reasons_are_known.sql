select vacancy_id, payload_hash, reason
from {{ ref('san_adzuna__job_versions_rejected') }},
    regexp_split_to_table(reject_reasons, ',') as reason
where reason not in ('missing_title', 'invalid_published_at', 'published_in_future', 'unknown_country')
