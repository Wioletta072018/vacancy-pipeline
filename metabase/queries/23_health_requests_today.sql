-- name: Запросов к API сегодня (квота бесплатного ключа ≈ 250/сутки)
-- dashboard: health
-- display: scalar
-- size: 6x3
select coalesce(sum(api_requests), 0) as api_requests
from marts.mart_pipeline_health
where run_date = current_date
