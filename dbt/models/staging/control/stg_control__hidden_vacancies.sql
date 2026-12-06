select
    vacancy_id,
    hidden_at
from {{ source('control', 'hidden_vacancies') }}
