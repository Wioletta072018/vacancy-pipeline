-- name: Последняя успешная загрузка
-- dashboard: health
-- display: scalar
-- size: 6x3
select max(last_success_at) as last_success_at
from marts.mart_pipeline_health
