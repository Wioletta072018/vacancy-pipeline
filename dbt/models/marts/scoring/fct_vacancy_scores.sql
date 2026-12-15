{{ config(
    grants={'select': ['bi_reader', 'admin_app']},
    indexes=[
        {'columns': ['score_id'], 'unique': true},
        {'columns': ['search_profile_id', 'rank_in_profile']},
    ],
) }}

{% set reference_ts = var('scoring_reference_ts', none) %}

with candidates as (

    select * from {{ ref('int_scoring__candidates') }}

),

rules as (

    select * from {{ ref('stg_control__scoring_rules') }}

),

fields as (

    select
        candidates.search_profile_id,
        candidates.vacancy_id,
        candidates.scoring_model_id,
        field.name,
        field.value
    from candidates
    cross join lateral (
        values
            ('title', candidates.job_title),
            ('description', candidates.description),
            ('employer', candidates.employer_name),
            ('location', candidates.location_name),
            ('category', candidates.category_tag),
            ('contract_type', candidates.contract_type),
            ('contract_time', candidates.contract_time),
            ('seniority', candidates.seniority),
            ('role_family', candidates.role_family)
    ) as field (name, value)
    where field.value is not null

),

rule_hits as (

    select
        fields.search_profile_id,
        fields.vacancy_id,
        rules.rule_id,
        rules.points,
        rules.rule_label
    from fields
    inner join rules
        on rules.scoring_model_id = fields.scoring_model_id
        and rules.rule_field = fields.name
    where case rules.match_type
        when 'contains' then strpos(lower(fields.value), lower(rules.rule_value)) > 0
        when 'equals' then lower(fields.value) = lower(rules.rule_value)
        when 'regex' then fields.value ~* rules.rule_value
        else false
    end

),

rule_totals as (

    select
        search_profile_id,
        vacancy_id,
        sum(points)                                                 as rule_points,
        string_agg(rule_label, '; ' order by points desc, rule_id)  as matched_rules
    from rule_hits
    group by 1, 2

),

scored as (

    select
        candidates.*,
        coalesce(rule_totals.rule_points, 0)                        as rule_points,
        rule_totals.matched_rules,
        case
            when candidates.salary_target is null
                or candidates.salary_mid is null
                or candidates.is_salary_outlier
                then 0
            else candidates.salary_weight
                * least(1, candidates.salary_mid / candidates.salary_target)
        end
        - case
            when candidates.is_salary_predicted and candidates.salary_mid is not null
                then candidates.predicted_salary_penalty
            else 0
        end                                                         as salary_points,
        case
            when candidates.published_at is null then 0
            else candidates.freshness_weight * power(
                0.5,
                greatest(
                    0,
                    extract(epoch from (
                        {% if reference_ts %}'{{ reference_ts }}'::timestamptz{% else %}current_timestamp{% endif %}
                        - candidates.published_at
                    )) / 86400.0
                ) / candidates.freshness_half_life_days
            )
        end                                                         as freshness_points
    from candidates
    left join rule_totals
        on rule_totals.search_profile_id = candidates.search_profile_id
        and rule_totals.vacancy_id = candidates.vacancy_id

)

select
    md5(search_profile_id::text || '|' || vacancy_id)::text        as score_id,
    search_profile_id::bigint                                       as search_profile_id,
    profile_name::text                                              as profile_name,
    scoring_model_name::text                                        as scoring_model_name,
    vacancy_id::text                                                as vacancy_id,
    job_title::text                                                 as job_title,
    employer_name::text                                             as employer_name,
    location_name::text                                             as location_name,
    country_code::text                                              as country_code,
    seniority::text                                                 as seniority,
    role_family::text                                               as role_family,
    salary_from::numeric(14, 2)                                     as salary_from,
    salary_to::numeric(14, 2)                                       as salary_to,
    currency_code::text                                             as currency_code,
    is_salary_predicted::boolean                                    as is_salary_predicted,
    is_salary_outlier::boolean                                      as is_salary_outlier,
    published_at::timestamptz                                       as published_at,
    vacancy_url::text                                               as vacancy_url,
    round(rule_points + salary_points + freshness_points, 2)::numeric(8, 2) as score,
    round(rule_points, 2)::numeric(8, 2)                            as rule_points,
    round(salary_points, 2)::numeric(8, 2)                          as salary_points,
    round(freshness_points, 2)::numeric(8, 2)                       as freshness_points,
    matched_rules::text                                             as matched_rules,
    row_number() over (
        partition by search_profile_id
        order by is_hidden, rule_points + salary_points + freshness_points desc,
            published_at desc nulls last, vacancy_id
    )::integer                                                      as rank_in_profile,
    is_hidden::boolean                                              as is_hidden,
    duplicates_in_group::integer                                    as duplicates_in_group,
    current_timestamp::timestamptz                                  as scored_at

from scored
