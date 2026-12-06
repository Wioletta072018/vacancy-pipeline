select
    id                          as search_profile_id,
    name                        as profile_name,
    enabled                     as is_enabled,
    country                     as country_code,
    what,
    nullif(location, '')        as location,
    interval_hours,
    scoring_model_id,
    salary_target
from {{ source('control', 'search_profiles') }}
