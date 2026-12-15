with mart as (

    select
        coalesce(sum(vacancies_published), 0) as canonical,
        coalesce(sum(duplicates_removed), 0)  as duplicates
    from {{ ref('mart_vacancies_daily') }}

),

fct as (

    select
        count(*) filter (where is_canonical)     as canonical,
        count(*) filter (where not is_canonical) as duplicates
    from {{ ref('fct_vacancies') }}
    where published_date is not null

)

select mart.canonical, fct.canonical as fct_canonical, mart.duplicates, fct.duplicates as fct_duplicates
from mart
cross join fct
where mart.canonical <> fct.canonical
    or mart.duplicates <> fct.duplicates
