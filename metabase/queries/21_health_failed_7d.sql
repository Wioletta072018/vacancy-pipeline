-- name: Упавших попыток за 7 дней
-- dashboard: health
-- display: scalar
-- size: 6x3
select coalesce(sum(runs_failed), 0) as runs_failed
from marts.mart_pipeline_health
where run_date >= current_date - 7
