-- One line for every privilege of backup_reader that is wrong; no output means it can read every table
-- of the public schema and write none. By object id: a name built in the select list can be evaluated
-- for a row the WHERE clause would have removed.
select c.relname || ': wrong privileges'
from pg_class c
where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p') and (
    not has_table_privilege('backup_reader', c.oid, 'SELECT')
    or has_table_privilege('backup_reader', c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE'))
union all
select 'schema public: may create' where has_schema_privilege('backup_reader', 'public', 'CREATE');
