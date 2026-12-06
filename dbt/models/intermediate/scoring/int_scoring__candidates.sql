with hits as (

    select distinct
        hits.search_profile_id,
        duplicates.canonical_vacancy_id as vacancy_id
    from {{ ref('stg_adzuna__search_hits') }} as hits
    inner join {{ ref('san_adzuna__vacancy_duplicates') }} as duplicates
        on duplicates.vacancy_id = hits.vacancy_id

),

default_model as (

    select scoring_model_id from {{ ref('stg_control__scoring_models') }}
    where is_default
    order by scoring_model_id
    limit 1

),

profiles as (

    select
        profiles.search_profile_id,
        profiles.profile_name,
        profiles.salary_target,
        models.scoring_model_id,
        coalesce(models.scoring_model_name, 'нет модели')  as scoring_model_name,
        coalesce(models.salary_weight, 0)                  as salary_weight,
        coalesce(models.freshness_weight, 0)               as freshness_weight,
        coalesce(models.freshness_half_life_days, 7)       as freshness_half_life_days,
        coalesce(models.predicted_salary_penalty, 0)       as predicted_salary_penalty
    from {{ ref('stg_control__search_profiles') }} as profiles
    left join {{ ref('stg_control__scoring_models') }} as models
        on models.scoring_model_id = coalesce(
            profiles.scoring_model_id, (select scoring_model_id from default_model)
        )

)

select
    profiles.*,
    vacancy.vacancy_id,
    vacancy.country_code,
    vacancy.job_title,
    vacancy.description,
    vacancy.employer_name,
    vacancy.location_name,
    vacancy.category_tag,
    vacancy.contract_type,
    vacancy.contract_time,
    vacancy.seniority,
    vacancy.role_family,
    vacancy.salary_from,
    vacancy.salary_to,
    vacancy.salary_mid,
    vacancy.currency_code,
    vacancy.is_salary_predicted,
    vacancy.is_salary_outlier,
    vacancy.published_at,
    vacancy.vacancy_url,
    duplicates.duplicates_in_group,
    hidden.vacancy_id is not null       as is_hidden

from hits
inner join profiles
    on profiles.search_profile_id = hits.search_profile_id
inner join {{ ref('int_adzuna__job_versions_ranked') }} as vacancy
    on vacancy.vacancy_id = hits.vacancy_id
    and vacancy.version_rank_desc = 1
inner join {{ ref('san_adzuna__vacancy_duplicates') }} as duplicates
    on duplicates.vacancy_id = hits.vacancy_id
left join {{ ref('stg_control__hidden_vacancies') }} as hidden
    on hidden.vacancy_id = hits.vacancy_id
