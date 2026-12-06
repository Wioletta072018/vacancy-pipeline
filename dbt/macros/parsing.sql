{% macro json_text(column) -%}
    nullif(btrim({{ column }} #>> '{{ "{" ~ varargs | join(",") ~ "}" }}'), '')
{%- endmacro %}

{% macro safe_numeric(expr) -%}
    case
        when {{ expr }} ~ '^-?\d+(\.\d+)?$' then ({{ expr }})::numeric
    end
{%- endmacro %}

{#
  '2026-11-12T10:40:00Z', '...+02:00', '...+0200' → timestamptz как есть;
  без смещения — время в часовом поясе источника (var source_timezone, для Adzuna — UTC).
#}
{% macro safe_timestamptz(expr) -%}
    case
        when {{ expr }} ~ '^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}(:?\d{2})?)$'
            then ({{ expr }})::timestamptz
        when {{ expr }} ~ '^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?)?$'
            then ({{ expr }})::timestamp at time zone '{{ var("source_timezone") }}'
    end
{%- endmacro %}
