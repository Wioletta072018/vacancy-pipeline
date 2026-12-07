{{ config(severity='warn') }}

with recent as (

    select
        count(*) filter (where reject_reasons is not null)     as rejected,
        count(*)                                               as total
    from {{ ref('san_adzuna__job_versions_validated') }}
    where loaded_at >= current_timestamp - interval '7 days'

)

select rejected, total, round(100.0 * rejected / total, 2) as reject_pct
from recent
where total > 0 and rejected::numeric / total > 0.05
