-- name: Загрузок с неполным окном за 7 дней
-- dashboard: health
-- display: scalar
-- size: 6x3
select coalesce(sum(runs_truncated), 0) as runs_truncated
from marts.mart_pipeline_health
where run_date >= current_date - 7
