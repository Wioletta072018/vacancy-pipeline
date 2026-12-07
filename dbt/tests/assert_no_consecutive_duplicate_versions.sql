select vacancy_id, payload_hash, content_hash
from (
    select
        vacancy_id,
        payload_hash,
        content_hash,
        lag(content_hash) over (partition by vacancy_id order by loaded_at, payload_hash) as prev_hash
    from {{ ref('san_adzuna__job_versions') }}
) as versions
where content_hash = prev_hash
