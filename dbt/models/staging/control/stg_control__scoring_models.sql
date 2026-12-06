select
    id                          as scoring_model_id,
    name                        as scoring_model_name,
    is_default,
    salary_weight,
    freshness_weight,
    freshness_half_life_days,
    predicted_salary_penalty
from {{ source('control', 'scoring_models') }}
