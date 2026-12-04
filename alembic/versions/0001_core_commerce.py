"""core commerce: tenants, api keys, categories, products, variants, orders

Revision ID: 0001
Revises:
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

# Every table with a tenant_id column gets row-level security (RLS).
TENANT_TABLES = ["categories", "products", "product_variants", "orders", "order_items"]

# asyncpg cannot run several statements in one prepared statement, so: one statement each.
STATEMENTS = [
    # ---- tenancy -------------------------------------------------------------------------
    """
    CREATE TABLE tenants (
        id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        name             text NOT NULL,
        slug             text NOT NULL UNIQUE,
        default_language text NOT NULL DEFAULT 'ar' CHECK (default_language IN ('ar', 'en')),
        created_at       timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE api_keys (
        id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id  uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
        key_hash   text NOT NULL UNIQUE,          -- sha256 of the key; the key itself is never stored
        label      text,
        created_at timestamptz NOT NULL DEFAULT now(),
        revoked_at timestamptz
    )
    """,
    "CREATE INDEX ix_api_keys_tenant ON api_keys (tenant_id)",
    # ---- catalog -------------------------------------------------------------------------
    # UNIQUE (tenant_id, id) exists so child tables can use a COMPOSITE foreign key
    # (tenant_id, x_id). That makes it impossible for a row of tenant A to point at tenant B.
    """
    CREATE TABLE categories (
        id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id  uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
        parent_id  uuid,
        slug       text NOT NULL,
        name_ar    text,
        name_en    text,
        created_at timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, slug),
        UNIQUE (tenant_id, id),
        FOREIGN KEY (tenant_id, parent_id) REFERENCES categories (tenant_id, id),
        CHECK (name_ar IS NOT NULL OR name_en IS NOT NULL)
    )
    """,
    # price is numeric(12,3): Jordanian dinar has 3 decimal places (1 JOD = 1000 fils).
    # search_tsv is a generated column: Postgres keeps it in sync, no application code needed.
    # 'simple' = no stemming/stop-words, safe for mixed Arabic/English (see README, week 2).
    """
    CREATE TABLE products (
        id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id      uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
        category_id    uuid,
        sku            text NOT NULL,
        name_ar        text,
        name_en        text,
        description_ar text,
        description_en text,
        price          numeric(12, 3) NOT NULL CHECK (price >= 0),
        currency       char(3) NOT NULL DEFAULT 'JOD',
        is_active      boolean NOT NULL DEFAULT true,
        attributes     jsonb NOT NULL DEFAULT '{}'::jsonb,
        search_tsv     tsvector GENERATED ALWAYS AS (
            to_tsvector('simple',
                coalesce(name_ar, '') || ' ' || coalesce(name_en, '') || ' ' ||
                coalesce(description_ar, '') || ' ' || coalesce(description_en, ''))
        ) STORED,
        created_at     timestamptz NOT NULL DEFAULT now(),
        updated_at     timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, sku),
        UNIQUE (tenant_id, id),
        FOREIGN KEY (tenant_id, category_id) REFERENCES categories (tenant_id, id),
        CHECK (name_ar IS NOT NULL OR name_en IS NOT NULL)
    )
    """,
    "CREATE INDEX ix_products_search ON products USING gin (search_tsv)",
    "CREATE INDEX ix_products_tenant_category ON products (tenant_id, category_id)",
    """
    CREATE FUNCTION set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        NEW.updated_at = now();
        RETURN NEW;
    END
    $$
    """,
    """
    CREATE TRIGGER trg_products_updated_at BEFORE UPDATE ON products
    FOR EACH ROW EXECUTE FUNCTION set_updated_at()
    """,
    """
    CREATE TABLE product_variants (
        id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id      uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
        product_id     uuid NOT NULL,
        sku            text NOT NULL,
        options        jsonb NOT NULL DEFAULT '{}'::jsonb,   -- e.g. {"size": "L", "color": "red"}
        price_override numeric(12, 3) CHECK (price_override >= 0),
        stock          integer NOT NULL DEFAULT 0 CHECK (stock >= 0),
        UNIQUE (tenant_id, sku),
        UNIQUE (tenant_id, id),
        FOREIGN KEY (tenant_id, product_id) REFERENCES products (tenant_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX ix_variants_product ON product_variants (tenant_id, product_id)",
    # ---- orders --------------------------------------------------------------------------
    """
    CREATE TABLE orders (
        id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id      uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
        customer_name  text NOT NULL,
        customer_phone text NOT NULL,
        status         text NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending', 'confirmed', 'shipped', 'delivered', 'cancelled')),
        total          numeric(12, 3) NOT NULL CHECK (total >= 0),
        currency       char(3) NOT NULL DEFAULT 'JOD',
        created_at     timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, id)
    )
    """,
    "CREATE INDEX ix_orders_tenant_created ON orders (tenant_id, created_at DESC)",
    # unit_price is copied from the product at purchase time on purpose: prices change later,
    # old orders must not.
    """
    CREATE TABLE order_items (
        id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id  uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
        order_id   uuid NOT NULL,
        product_id uuid NOT NULL,
        quantity   integer NOT NULL CHECK (quantity > 0),
        unit_price numeric(12, 3) NOT NULL CHECK (unit_price >= 0),
        FOREIGN KEY (tenant_id, order_id) REFERENCES orders (tenant_id, id) ON DELETE CASCADE,
        FOREIGN KEY (tenant_id, product_id) REFERENCES products (tenant_id, id)
    )
    """,
    "CREATE INDEX ix_order_items_order ON order_items (tenant_id, order_id)",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)

    # Row-level security: the database itself hides other tenants' rows.
    # nullif(...,'') matters: after a transaction ends, the setting can read back as an empty
    # string, and ''::uuid would raise an error instead of matching nothing.
    for table in TENANT_TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation ON {table}
            USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
            WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)
            """
        )

    # Least privilege for the API role: it can read tenants/api_keys (to authenticate) but
    # only a migration/admin connection can create or change them.
    op.execute("GRANT SELECT ON tenants, api_keys TO app_user")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON "
        + ", ".join(TENANT_TABLES)
        + " TO app_user"
    )


def downgrade() -> None:
    for table in reversed(TENANT_TABLES):
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP FUNCTION set_updated_at()")
    op.execute("DROP TABLE api_keys")
    op.execute("DROP TABLE tenants")
