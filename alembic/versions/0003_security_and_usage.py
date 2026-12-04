"""security hardening (Supabase-safe) + per-tenant usage tracking

Revision ID: 0003
Revises: 0002

Why this migration exists
- Supabase gives its built-in API roles (anon, authenticated) broad rights on new tables in the
  public schema and exposes that schema through its REST API. This API talks to Postgres directly,
  so those roles should see nothing: we turn on RLS for the two tables that had none and revoke
  their default rights. On plain Docker Postgres those roles do not exist and the block is skipped.
- usage_events records tokens and cost per shop, so "what does shop X cost me" is a SQL query.
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

STATEMENTS = [
    # cost_usd is NULL when the provider did not report a price (never guess one).
    """
    CREATE TABLE usage_events (
        id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id     uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
        kind          text NOT NULL CHECK (kind IN ('llm', 'embedding', 'rerank')),
        provider      text NOT NULL,
        model         text NOT NULL,
        input_tokens  integer NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
        output_tokens integer NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),
        cost_usd      numeric(12, 6),
        created_at    timestamptz NOT NULL DEFAULT now()
    )
    """,
    "CREATE INDEX ix_usage_tenant_created ON usage_events (tenant_id, created_at DESC)",
    "ALTER TABLE usage_events ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE usage_events FORCE ROW LEVEL SECURITY",
    """
    CREATE POLICY tenant_isolation ON usage_events
    USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
    """,
    # Append-only for the API role: it can record usage but never edit or delete it.
    "GRANT SELECT, INSERT ON usage_events TO app_user",
    # tenants and api_keys had no RLS. Turn it on (not FORCE: the owner still runs the admin CLI)
    # and give app_user an explicit read policy so API-key lookup keeps working.
    "ALTER TABLE tenants ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE api_keys ENABLE ROW LEVEL SECURITY",
    "CREATE POLICY app_user_read ON tenants FOR SELECT TO app_user USING (true)",
    "CREATE POLICY app_user_read ON api_keys FOR SELECT TO app_user USING (true)",
]

REVOKE_SUPABASE_API_ROLES = """
DO $$
DECLARE r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM %I', r);
            EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM %I', r);
        END IF;
    END LOOP;
END
$$
"""


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)
    op.execute(REVOKE_SUPABASE_API_ROLES)


def downgrade() -> None:
    op.execute("DROP POLICY app_user_read ON api_keys")
    op.execute("DROP POLICY app_user_read ON tenants")
    op.execute("ALTER TABLE api_keys DISABLE ROW LEVEL SECURITY")
    op.execute("ALTER TABLE tenants DISABLE ROW LEVEL SECURITY")
    op.execute("DROP TABLE usage_events")
