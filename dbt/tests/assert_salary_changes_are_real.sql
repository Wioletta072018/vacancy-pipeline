select *
from {{ ref('fct_vacancy_salary_changes') }}
where new_salary_from is not distinct from prev_salary_from
    and new_salary_to is not distinct from prev_salary_to
    and new_is_salary_predicted is not distinct from prev_is_salary_predicted
