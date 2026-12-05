{% macro seniority(title) -%}
    case
        when {{ title }} is null then 'Не указан'
        when {{ title }} ~* '\m(head|principal|staff|lead|director|chief|vp)\M' then 'Lead+'
        when {{ title }} ~* '\m(senior|sr)\M' then 'Senior'
        when {{ title }} ~* '\m(junior|jr|graduate|grad|intern|internship|trainee|entry|werkstudent|praktikant|stagiaire|stażysta)\M'
            then 'Junior'
        else 'Middle / не указан'
    end
{%- endmacro %}
