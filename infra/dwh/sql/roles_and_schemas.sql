\set ON_ERROR_STOP on

select format('create role %I login', r)
from unnest(array['loader', 'transformer', 'bi_reader', 'admin_app']) as r
where not exists (select 1 from pg_roles where rolname = r)
\gexec

alter role loader      password :'loader_password';
alter role transformer password :'transformer_password';
alter role bi_reader   password :'bi_password';
alter role admin_app   password :'admin_password';

revoke all on database :"dbname" from public;
grant connect on database :"dbname" to loader, transformer, bi_reader, admin_app;
-- временные таблицы нужны dbt (unit-тесты, delete+insert в инкрементах)
grant temporary on database :"dbname" to transformer;
revoke create on schema public from public;

-- raw: пишет только loader, transformer читает
create schema if not exists raw authorization loader;
grant usage on schema raw to transformer;
alter default privileges for role loader in schema raw grant select on tables to transformer;
grant select on all tables in schema raw to transformer;

-- слои dbt принадлежат transformer; CREATE на БД нужен dbt для служебных схем (audit)
grant create on database :"dbname" to transformer;
create schema if not exists staging      authorization transformer;
-- санитайз-зона: проверенные, нормализованные, дедуплицированные данные + карантин отбраковки.
-- BI сюда доступа не имеет: в карантине лежат сырые JSON
create schema if not exists sanitized    authorization transformer;
create schema if not exists intermediate authorization transformer;
create schema if not exists marts        authorization transformer;

-- BI видит только витрины (дополнительно dbt выдаёт grants в конфиге моделей)
grant usage on schema marts to bi_reader;
alter default privileges for role transformer in schema marts grant select on tables to bi_reader;
grant select on all tables in schema marts to bi_reader;

-- control: конфигурация из админки (поисковые задания, модели скоринга, заявки на запуск).
-- Таблицы создают миграции Django; доступ к ним выдаёт миграция точечно — таблицы
-- пользователей и сессий админки не видны ни загрузчику, ни dbt.
create schema if not exists control authorization admin_app;
grant usage on schema control to loader, transformer;

-- админка читает журнал загрузок (гранты на таблицы выдаёт DDL загрузчика) и скоринг (гранты dbt)
grant usage on schema raw to admin_app;
grant usage on schema marts to admin_app;
