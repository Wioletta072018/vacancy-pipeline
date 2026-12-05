do $$
begin
    if not exists (select 1 from pg_namespace where nspname = 'raw') then
        create schema raw;
    end if;
end
$$;

-- Одна строка на попытку загрузки, включая ретраи Airflow
create table if not exists raw.load_runs (
    load_id           bigint generated always as identity primary key,
    source            text        not null,
    dag_run_id        text,
    search_profile_id bigint,  -- null — разовая загрузка из CLI
    run_request_id    bigint,
    query             jsonb,
    window_start      timestamptz not null,
    window_end        timestamptz not null,
    countries         text[]      not null default '{}',
    status            text        not null default 'running'
                      check (status in ('running', 'success', 'failed')),
    started_at        timestamptz not null default now(),
    finished_at       timestamptz,
    requests          integer     not null default 0,  -- HTTP-запросы, включая ретраи
    pages             integer     not null default 0,
    api_count         integer     not null default 0,  -- сумма count из API
    fetched           integer     not null default 0,
    in_window         integer     not null default 0,  -- created внутри окна
    unique_fetched    integer     not null default 0,
    inserted          integer     not null default 0,  -- новые версии
    skipped           integer     not null default 0,  -- версия уже была
    invalid           integer     not null default 0,  -- записи без id
    truncated         boolean     not null default false,  -- окно покрыто не полностью
    stop_reasons      text,  -- страна:причина остановки
    error             text
);
comment on table raw.load_runs is 'Журнал загрузок из Adzuna API: окно, статус, счётчики, полнота';
create index if not exists ix_load_runs_profile_finished
    on raw.load_runs (search_profile_id, status, finished_at desc);
create index if not exists ix_load_runs_started_at on raw.load_runs (started_at);

-- Версия = уникальный sha256 канонического JSON; ON CONFLICT DO NOTHING делает вставку идемпотентной
create table if not exists raw.adzuna_job_versions (
    country_code      char(2)     not null,
    job_id            text        not null,
    payload_hash      char(64)    not null,
    payload           jsonb       not null,
    source_created_at timestamptz,
    loaded_at         timestamptz not null default now(),
    load_id           bigint      not null references raw.load_runs (load_id),
    primary key (country_code, job_id, payload_hash)
);
comment on table raw.adzuna_job_versions is 'Сырые JSON вакансий Adzuna, одна строка на версию';
comment on column raw.adzuna_job_versions.loaded_at is
    'Первое появление версии в DWH; водяной знак инкрементальных моделей dbt';
create index if not exists ix_adzuna_versions_loaded_at
    on raw.adzuna_job_versions (loaded_at);
create index if not exists ix_adzuna_versions_created_at
    on raw.adzuna_job_versions (source_created_at);

-- Какие вакансии нашло задание. Внешнего ключа на control нет: удаление задания не трогает raw
create table if not exists raw.search_hits (
    search_profile_id bigint      not null,
    country_code      char(2)     not null,
    job_id            text        not null,
    first_load_id     bigint      not null references raw.load_runs (load_id),
    last_load_id      bigint      not null references raw.load_runs (load_id),
    first_seen_at     timestamptz not null default now(),
    last_seen_at      timestamptz not null default now(),
    primary key (search_profile_id, country_code, job_id)
);
comment on table raw.search_hits is 'Связь «поисковое задание → вакансия»';
create index if not exists ix_search_hits_job on raw.search_hits (country_code, job_id);

-- Админка показывает журнал загрузок; без роли admin_app (CI, тесты) грант пропускается
do $$
begin
    if exists (select 1 from pg_roles where rolname = 'admin_app') then
        grant select on raw.load_runs, raw.search_hits to admin_app;
    end if;
end
$$;
