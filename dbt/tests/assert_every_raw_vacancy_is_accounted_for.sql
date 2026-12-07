with raw_vacancies as (

    select distinct country_code::text || '-' || job_id as vacancy_id
    from {{ source('adzuna', 'job_versions') }}

),

fct as (

    select vacancy_id from {{ ref('fct_vacancies') }}

),

rejected_only as (

    select vacancy_id from {{ ref('san_adzuna__job_versions_rejected') }}
    except
    select vacancy_id from {{ ref('san_adzuna__job_versions') }}

),

lost as (

    select vacancy_id from raw_vacancies
    except
    select vacancy_id from fct
    except
    select vacancy_id from rejected_only

),

phantom as (

    select vacancy_id from fct
    except
    select vacancy_id from raw_vacancies

)

select vacancy_id, 'есть в raw, нет ни в витрине, ни в карантине' as problem from lost
union all
select vacancy_id, 'есть в витрине, нет в raw' as problem from phantom
