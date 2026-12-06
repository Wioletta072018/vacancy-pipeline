select
    id                          as rule_id,
    scoring_model_id,
    field                       as rule_field,
    match_type,
    btrim(value)                as rule_value,
    points,
    position,
    case field
        when 'title' then 'название'
        when 'description' then 'описание'
        when 'employer' then 'работодатель'
        when 'location' then 'место'
        when 'category' then 'категория'
        when 'contract_type' then 'договор'
        when 'contract_time' then 'занятость'
        when 'seniority' then 'уровень'
        when 'role_family' then 'роль'
        else field
    end
        || case match_type when 'equals' then ' = ' when 'regex' then ' ~ ' else ' содержит ' end
        || btrim(value) || ' '
        || case when points >= 0 then '+' else '' end
        || trim_scale(points)::text            as rule_label  -- 25.00 → 25, 5.50 → 5.5
from {{ source('control', 'scoring_rules') }}
where enabled
