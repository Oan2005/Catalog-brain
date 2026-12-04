"""knowledge base: documents, chunks, product embeddings (pgvector)

Revision ID: 0002
Revises: 0001

The embedding dimension (1024) matches bge-m3 and Qwen3-Embedding-0.6B (full size).
Models with other sizes: truncate (Matryoshka models) or add a new column and re-embed.
Every chunk records which model made its vector, so you can compare models and re-embed safely.
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TENANT_TABLES = ["documents", "chunks", "product_embeddings"]

STATEMENTS = [
    "CREATE EXTENSION IF NOT EXISTS vector",
    # content_hash + UNIQUE (tenant_id, content_hash) = idempotent ingestion:
    # uploading the same file twice cannot create duplicate documents.
    """
    CREATE TABLE documents (
        id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id    uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
        kind         text NOT NULL DEFAULT 'other'
                     CHECK (kind IN ('policy', 'faq', 'product_sheet', 'other')),
        title        text NOT NULL,
        language     text CHECK (language IN ('ar', 'en')),
        content_hash text NOT NULL,
        status       text NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'processing', 'ready', 'failed')),
        error        text,
        created_at   timestamptz NOT NULL DEFAULT now(),
        UNIQUE (tenant_id, content_hash),
        UNIQUE (tenant_id, id)
    )
    """,
    """
    CREATE TABLE chunks (
        id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
        tenant_id   uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
        document_id uuid NOT NULL,
        chunk_index integer NOT NULL,
        content     text NOT NULL,
        token_count integer,
        embedding   vector(1024),
        embedding_model text,
        content_tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple', content)) STORED,
        created_at  timestamptz NOT NULL DEFAULT now(),
        UNIQUE (document_id, chunk_index),
        FOREIGN KEY (tenant_id, document_id) REFERENCES documents (tenant_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX ix_chunks_document ON chunks (tenant_id, document_id)",
    "CREATE INDEX ix_chunks_tsv ON chunks USING gin (content_tsv)",
    "CREATE INDEX ix_chunks_embedding ON chunks USING hnsw (embedding vector_cosine_ops)",
    """
    CREATE TABLE product_embeddings (
        product_id uuid PRIMARY KEY,
        tenant_id  uuid NOT NULL REFERENCES tenants (id) ON DELETE CASCADE,
        model      text NOT NULL,
        embedding  vector(1024) NOT NULL,
        updated_at timestamptz NOT NULL DEFAULT now(),
        FOREIGN KEY (tenant_id, product_id) REFERENCES products (tenant_id, id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX ix_product_embeddings_hnsw ON product_embeddings "
    "USING hnsw (embedding vector_cosine_ops)",
]


def upgrade() -> None:
    for stmt in STATEMENTS:
        op.execute(stmt)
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
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON " + ", ".join(TENANT_TABLES) + " TO app_user"
    )


def downgrade() -> None:
    for table in reversed(TENANT_TABLES):
        op.execute(f"DROP TABLE {table}")
