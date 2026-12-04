-- Runs once, on first start of an empty database volume (as the superuser).
-- Also executed by tests/conftest.py against the test container.
CREATE EXTENSION IF NOT EXISTS vector;

-- The API must NOT connect as a superuser or table owner: both bypass row-level security.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'app_user') THEN
        CREATE ROLE app_user LOGIN PASSWORD 'app_password' NOSUPERUSER NOBYPASSRLS;
    END IF;
END
$$;
