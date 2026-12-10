-- name: Загрузки по дням
-- dashboard: health
-- display: bar
-- size: 24x7
-- viz: {"graph.dimensions": ["run_date"], "graph.metrics": ["versions_inserted", "versions_skipped", "api_requests"]}
select run_date, versions_inserted, versions_skipped, api_requests, runs_success, runs_failed, runs_truncated
from marts.mart_pipeline_health
where run_date >= current_date - 30
order by run_date
