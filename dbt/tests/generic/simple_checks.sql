{% test non_negative(model, column_name) %}

select {{ column_name }}
from {{ model }}
where {{ column_name }} < 0

{% endtest %}


{% test not_in_future(model, column_name, tolerance='1 day') %}

select {{ column_name }}
from {{ model }}
where {{ column_name }} > current_timestamp + interval '{{ tolerance }}'

{% endtest %}


{# Модель не должна быть пустой: пустая витрина = сломанный дашборд без ошибок. #}
{% test has_rows(model, min_rows=1) %}

select row_count
from (select count(*) as row_count from {{ model }}) as counted
where row_count < {{ min_rows }}

{% endtest %}
