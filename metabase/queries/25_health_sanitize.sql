-- name: Санитайз-зона по дням: прошло проверки, в карантине, ложных версий
-- dashboard: health
-- display: bar
-- size: 24x7
-- viz: {"graph.dimensions": ["run_date"], "graph.metrics": ["versions_sanitized", "versions_rejected", "versions_collapsed"], "stackable.stack_type": "stacked"}
select run_date, versions_sanitized, versions_rejected, versions_collapsed
from marts.mart_pipeline_health
where run_date >= current_date - 30
order by run_date
