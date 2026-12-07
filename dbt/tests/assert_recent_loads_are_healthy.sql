{{ config(severity='warn') }}

with recent as (

    select *
    from {{ ref('stg_adzuna__load_runs') }}
    where started_at >= current_timestamp - interval '7 days'

),

failed_without_success as (

    select f.load_id, f.window_start, f.window_end, 'failed, нет успешного повтора' as problem
    from recent as f
    where f.status = 'failed'
        and not exists (
            select 1
            from recent as s
            where s.status = 'success'
                and s.search_profile_id is not distinct from f.search_profile_id
                and s.window_start <= f.window_start
                and s.window_end >= f.window_end
                and s.started_at > f.started_at
        )
        and (
            f.search_profile_id is null
            or f.search_profile_id in (
                select search_profile_id from {{ ref('stg_control__search_profiles') }}
            )
        )

),

truncated as (

    select load_id, window_start, window_end, 'окно покрыто не полностью' as problem
    from recent
    where status = 'success'
        and truncated

)

select * from failed_without_success
union all
select * from truncated
