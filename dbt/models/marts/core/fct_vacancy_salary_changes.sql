select
    vacancy_id,
    version_number,
    country_code,
    currency_code,
    role_family,
    loaded_at                      as detected_at,
    prev_loaded_at,
    prev_salary_from,
    prev_salary_to,
    salary_from                    as new_salary_from,
    salary_to                      as new_salary_to,
    prev_salary_mid,
    salary_mid                     as new_salary_mid,
    prev_is_salary_predicted,
    is_salary_predicted            as new_is_salary_predicted,
    round(
        100.0 * (salary_mid - prev_salary_mid) / nullif(prev_salary_mid, 0), 2
    )                              as change_pct,
    case
        when prev_salary_mid is null then 'salary_added'
        when salary_mid is null then 'salary_removed'
        when prev_is_salary_predicted and not is_salary_predicted then 'became_advertised'
        when salary_mid > prev_salary_mid then 'increase'
        when salary_mid < prev_salary_mid then 'decrease'
        else 'range_changed'
    end                            as change_type

from {{ ref('int_adzuna__job_versions_ranked') }}
where version_number > 1
    and (
        salary_from is distinct from prev_salary_from
        or salary_to is distinct from prev_salary_to
        or is_salary_predicted is distinct from prev_is_salary_predicted
    )
