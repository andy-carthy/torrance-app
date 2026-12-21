-- Provision dedicated non-superuser runtime role so PostgreSQL RLS policies
-- are strictly enforced on all application connections.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'torrance_app') THEN
        CREATE ROLE torrance_app LOGIN PASSWORD 'torrance_dev_password' NOSUPERUSER NOCREATEDB NOCREATEROLE;
    END IF;
END
$$;

GRANT CONNECT ON DATABASE torrance TO torrance_app;
