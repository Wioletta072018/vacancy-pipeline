with runs as (

    select
        (started_at at time zone 'UTC')::date                    as run_date,
        count(*)                                                 as runs_total,
        count(*) filter (where status = 'success')               as runs_success,
        count(*) filter (where status = 'failed')                as runs_failed,
        count(*) filter (where status = 'running')               as runs_running,
        count(*) filter (where status = 'success' and truncated) as runs_truncated,
        sum(requests)                                            as api_requests,
        sum(inserted)                                            as versions_inserted,
        sum(skipped)                                             as versions_skipped,
        sum(fetched)                                             as records_fetched,
        sum(invalid)                                             as records_invalid,
        max(duration_seconds)                                    as max_duration_seconds,
        max(finished_at) filter (where status = 'success')       as last_success_at
    from {{ ref('stg_adzuna__load_runs') }}
    group by 1

),

sanitize as (

    select
        (validated.loaded_at at time zone 'UTC')::date           as run_date,
        count(*) filter (where validated.reject_reasons is not null)
                                                                 as versions_rejected,
        count(*) filter (
            where validated.reject_reasons is null and kept.payload_hash is null
        )                                                        as versions_collapsed,
        count(kept.payload_hash)                                 as versions_sanitized
    from {{ ref('san_adzuna__job_versions_validated') }} as validated
    left join {{ ref('san_adzuna__job_versions') }} as kept
        on kept.vacancy_id = validated.vacancy_id
        and kept.payload_hash = validated.payload_hash
    group by 1

)

select
    coalesce(runs.run_date, sanitize.run_date)                   as run_date,
    coalesce(runs.runs_total, 0)                                 as runs_total,
    coalesce(runs.runs_success, 0)                               as runs_success,
    coalesce(runs.runs_failed, 0)                                as runs_failed,
    coalesce(runs.runs_running, 0)                               as runs_running,
    coalesce(runs.runs_truncated, 0)                             as runs_truncated,
    coalesce(runs.api_requests, 0)                               as api_requests,
    coalesce(runs.versions_inserted, 0)                          as versions_inserted,
    coalesce(runs.versions_skipped, 0)                           as versions_skipped,
    coalesce(runs.records_fetched, 0)                            as records_fetched,
    coalesce(runs.records_invalid, 0)                            as records_invalid,
    coalesce(sanitize.versions_sanitized, 0)                     as versions_sanitized,
    coalesce(sanitize.versions_rejected, 0)                      as versions_rejected,
    coalesce(sanitize.versions_collapsed, 0)                     as versions_collapsed,
    runs.max_duration_seconds,
    runs.last_success_at

from runs
full outer join sanitize on sanitize.run_date = runs.run_date
