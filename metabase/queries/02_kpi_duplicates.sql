-- name: Доля кросс-постов, убранных дедупликацией, %
-- dashboard: market
-- display: scalar
-- size: 6x3
select round(100.0 * count(*) filter (where not is_canonical) / nullif(count(*), 0), 1) as pct
from marts.fct_vacancies
