-- Optional: password lookup for PgBouncer instead of a static userlist.
--
-- Install as a superuser (the function reads pg_shadow), then point
-- pgbouncer.ini at it:
--   auth_user = paroll_auth
--   auth_query = SELECT usename, passwd FROM pgbouncer.get_auth($1)
--
-- This keeps tenant roles dynamic: creating a tenant no longer requires
-- editing a file and reloading PgBouncer.

CREATE SCHEMA IF NOT EXISTS pgbouncer;

CREATE OR REPLACE FUNCTION pgbouncer.get_auth(p_usename TEXT)
RETURNS TABLE(usename TEXT, passwd TEXT)
LANGUAGE plpgsql
SECURITY DEFINER
AS $$
BEGIN
    RETURN QUERY
    SELECT usename::text, passwd::text
    FROM pg_shadow
    WHERE usename = p_usename;
END;
$$;

REVOKE ALL ON FUNCTION pgbouncer.get_auth(TEXT) FROM PUBLIC;

-- Dedicated lookup role: LOGIN, no database privileges, only this function.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'paroll_auth') THEN
        CREATE ROLE paroll_auth LOGIN PASSWORD 'replace-me';
    END IF;
END $$;

GRANT USAGE ON SCHEMA pgbouncer TO paroll_auth;
GRANT EXECUTE ON FUNCTION pgbouncer.get_auth(TEXT) TO paroll_auth;
