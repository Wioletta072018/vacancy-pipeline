{% macro clean_text(expr) -%}
    nullif(btrim(regexp_replace(
        -- &amp; последним: «&amp;lt;» не должен стать «<»
        replace(replace(replace(replace(replace(replace(replace(
            regexp_replace({{ expr }}, '<[^>]*>', '', 'g'),
            '&nbsp;', ' '), '&quot;', '"'), '&#39;', ''''), '&apos;', ''''),
            '&lt;', '<'), '&gt;', '>'), '&amp;', '&'),
        '\s+', ' ', 'g')), '')
{%- endmacro %}

{# Ключ названия: нижний регистр, без пометок «(m/w/d)», «(H/F)» и пунктуации. Вход — после clean_text. #}
{% macro title_key(expr) -%}
    nullif(btrim(regexp_replace(regexp_replace(
        regexp_replace(lower({{ expr }}), '\((?:[a-z]{1,3}|all genders?|divers)(?:\s*/\s*[a-z]{1,3})*\)', ' ', 'g'),
        '[^[:alnum:]]+', ' ', 'g'), '\s+', ' ', 'g')), '')
{%- endmacro %}

{#
  Ключ работодателя: нижний регистр, без точек и пунктуации, без юрформы в конце названия
  (Ltd = Limited, GmbH & Co. KG, B.V. = BV, Sp. z o.o.). Только в конце: «Co-op Food» не трогается.
#}
{% macro employer_key_text(expr) -%}
    nullif(btrim(regexp_replace(regexp_replace(
        regexp_replace(lower(replace({{ expr }}, '.', '')), '[^[:alnum:]]+', ' ', 'g'),
        '(\s+(ltd|limited|plc|llp|llc|inc|incorporated|corp|corporation|co|company|gmbh|ag|kg|se|ug|bv|nv|sas|sa|sarl|spa|srl|sp|z|oo|pty|pte))+\s*$',
        '', 'g'), '\s+', ' ', 'g')), '')
{%- endmacro %}

{# Хэш выражений: NULL кодируется явно, поэтому ('a', NULL) и (NULL, 'a') различаются. #}
{% macro hash_of(expressions) -%}
    md5(
        {%- for e in expressions %}
        coalesce(({{ e }})::text, '∅'){% if not loop.last %} || '␟' ||{% endif %}
        {%- endfor %}
    )
{%- endmacro %}
