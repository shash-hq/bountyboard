-- A role that can read the application's tables and nothing else, for the nightly dump.
-- Run once in the Supabase SQL editor, as the same role that runs the migrations (postgres), so that
-- the default privileges cover tables later migrations create. Replace the password; do NOT commit it.
-- Use only letters and digits in it, so that it needs no escaping inside a connection URL.
create role backup_reader with login password '<choose-a-long-password>';

grant usage on schema public to backup_reader;
grant select on all tables in schema public to backup_reader;
grant select on all sequences in schema public to backup_reader;
alter default privileges in schema public grant select on tables to backup_reader;
alter default privileges in schema public grant select on sequences to backup_reader;

alter role backup_reader set default_transaction_read_only = on;
