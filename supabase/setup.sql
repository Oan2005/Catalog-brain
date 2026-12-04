-- Run ONCE in the Supabase dashboard: SQL Editor, as the postgres user. Then run the migrations
-- (`alembic upgrade head`) over a DIRECT connection, see .env.supabase.example.
--
-- This is the Supabase equivalent of docker/initdb/01-init.sql.

-- 1. pgvector, in the schema Supabase keeps extensions in.
CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA extensions;

-- 2. The role the API connects as. It must NOT be able to bypass row-level security, which is why
--    the API never uses the postgres user. REPLACE THE PASSWORD with a long random one: this is a
--    real credential on a database that is reachable from the internet.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_user') THEN
        CREATE ROLE app_user LOGIN PASSWORD 'REPLACE_WITH_A_LONG_RANDOM_PASSWORD'
            NOSUPERUSER NOBYPASSRLS;
    END IF;
END
$$;

-- 3. The vector type lives in the extensions schema, so app_user must be able to find it.
ALTER ROLE app_user SET search_path = public, extensions;
GRANT USAGE ON SCHEMA public TO app_user;
GRANT USAGE ON SCHEMA extensions TO app_user;

-- 4. After the migrations ran, check the security advisor in the Supabase dashboard (or ask Claude
--    to run it): it should report no tables readable by the anon role.
