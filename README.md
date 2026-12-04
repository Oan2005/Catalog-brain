# Catalog Brain

Multi-tenant AI search and Q&A API for online stores (Arabic + English).
Portfolio project: the goal is production habits (schema design, async, queues, tests, evals,
observability, deployment), not another RAG demo.

## Layers

| Layer | Job | Where |
|---|---|---|
| API | API-key auth, validation, rate limits | `app/routers/`, `app/db.py` (`tenant_session`) |
| Services | Business logic: catalog, ingestion, search, answers | `app/services/` (you add these, week 2+) |
| Provider adapters | One interface each for the LLM, embeddings, reranker | `app/providers/` |
| Background jobs | Parse, chunk, embed, store uploads | ARQ worker + Redis (week 3) |
| Data | Products, documents, vectors, tenant isolation | Postgres: pgvector + full-text + RLS (`alembic/`) |
| Quality | Usage and cost per shop, traces, eval tests | `app/usage.py`, Langfuse + eval harness (weeks 5-6) |

Services take an `LLMProvider` / `EmbeddingProvider`, never OpenRouter or Hugging Face directly.
Changing a model is a settings change, and tests pass fakes that cost nothing.

## Run it locally (Docker Postgres, fake models, no keys needed)

```bash
make setup          # copies .env.example to .env
make up             # postgres(pgvector) + redis + migrations + api on :8000
make tenant name="La Lumiere" slug=la-lumiere     # prints an API key, shown once
curl -X POST localhost:8000/v1/products -H "X-API-Key: <key>" -H "Content-Type: application/json" \
  -d '{"sku":"CK-1","name_ar":"كوكيز","name_en":"Cookies","price":"4.500"}'
curl "localhost:8000/v1/search?q=cookies" -H "X-API-Key: <key>"
```
API docs: http://localhost:8000/docs

Tests (need Docker running; they start a throwaway pgvector container and use fake providers):
```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

## Run it on Supabase

1. Create a Supabase project and open the SQL editor. Paste `supabase/setup.sql`, set a long random
   password for `app_user`, run it.
2. `cp .env.supabase.example .env.supabase` and fill it in from the dashboard's **Connect** button.
3. `make up-supabase` (runs migrations over the direct connection, then starts the API).

Three Supabase facts the config already handles, so you don't hit them blind:

- **Pooler modes.** Transaction mode (port 6543) does not support prepared statements, which asyncpg
  uses by default. `DATABASE_POOL_MODE=transaction` turns the statement caches off and drops the
  client-side pool (`make_engine` in `app/db.py`). Direct and session-mode connections keep prepared
  statements, so use one of those for migrations (`MIGRATION_DATABASE_URL`).
- **Free plan.** 500 MB database, projects pause after a week of inactivity. Fine for development,
  not for customers. Pro never pauses.
- **Exposed tables.** Supabase exposes the `public` schema through its REST API and gives its `anon`
  and `authenticated` roles broad rights on new tables. Migration 0003 enables RLS on `tenants` and
  `api_keys` and revokes those rights. Also run the Security Advisor in the dashboard after migrating.

## Providers

Set in `.env` (see `.env.example`):

| Setting | Values |
|---|---|
| `EMBEDDING_PROVIDER` | `openrouter` (API), `local` (sentence-transformers), `fake` |
| `EMBEDDING_MODEL` | e.g. `qwen/qwen3-embedding-0.6b` (OpenRouter id) or `BAAI/bge-m3` (local) |
| `EMBEDDING_DIM` | `1024`. Must equal the `vector(1024)` columns in migration 0002 |
| `LLM_PROVIDER` | `openrouter` or `fake` |
| `LLM_MODEL`, `LLM_FALLBACK_MODELS`, `OPENROUTER_API_KEY` | pick on openrouter.ai/models |

- **Free OpenRouter models** (ids ending in `:free`) have a small per-day request cap shared across all
  of them. Use them to poke around. Put a little credit on the account (or use a cheap paid model) for
  eval runs, or your first 50-question eval will hit the cap.
- **Query vs document prefixes** matter and differ per model (`app/providers/prefixes.py`): Qwen3 wants
  an instruction on queries, E5 wants `query:` / `passage:`, EmbeddingGemma wants task prompts. Add a
  preset when you try a new model.
- **Local models**: `pip install -e ".[local]"` pulls in PyTorch. Use it to compare models offline.
  EmbeddingGemma outputs 768 dims, so it needs `EMBEDDING_DIM=768` and a new migration, or truncation
  (only valid for Matryoshka models).
- Every chunk stores the `embedding_model` that made its vector, and `usage_events` records tokens and
  cost per shop: `record_usage()` after every provider call.

## How tenant isolation works (read this before touching the schema)

1. Every tenant-owned table has `tenant_id` and a **row-level security** policy.
2. The API connects as `app_user` (non-superuser, `NOBYPASSRLS`). Superusers and table owners
   skip RLS, which is why migrations/CLI use a separate owner connection.
3. Per request, `tenant_session` resolves the API key, then `set_tenant()` runs
   `set_config('app.tenant_id', ..., true)`. `true` = transaction-local, so pooled connections
   can't leak a tenant into the next request. Background workers call `set_tenant()` per job.
4. Child tables use **composite foreign keys** `(tenant_id, parent_id)`, so a row can never
   reference another tenant's row even if the application has a bug.
5. Queries contain no `WHERE tenant_id`. The tests prove isolation for products, usage and vector
   search, including a raw `app_user` connection that sees zero rows.
6. `app_user` has least privilege: it cannot write `tenants`/`api_keys`, and `usage_events` is
   append-only for it.

## Layout
```
app/            FastAPI app: config, db + tenant session, models, schemas, routers, cli
app/providers/  LLM / embedding / reranker contracts, OpenRouter + local + fake adapters, prefixes
app/usage.py    per-tenant token and cost recording
alembic/        hand-written SQL migrations (0001 commerce, 0002 knowledge, 0003 security + usage)
supabase/       one-time setup SQL for a Supabase project
docker/initdb/  creates the pgvector extension and app_user for the local Docker database
tests/          pytest + testcontainers against real Postgres; provider tests use a fake HTTP layer
```

## Checklist

Week 1 (still yours, unchanged)
- [ ] Run everything; fix whatever breaks on your machine. I could not execute any of this where I wrote
      it (no Docker or network), so expect a few small fixes.
- [ ] Read all three migrations. For each index and constraint, write one sentence in
      `docs/schema-decisions.md` on *why it exists*. Delete or change anything you disagree with.
- [ ] Draw the ER diagram from the migrations and put it in the README
- [ ] Add ORM models + endpoints for variants and orders (order creation = one transaction that
      inserts the order and its items and copies `unit_price`; test the rollback case)
- [ ] Add PATCH/DELETE for products; write the tests first
- [ ] Insert ~10k fake products and `EXPLAIN ANALYZE` `/v1/search`; confirm the GIN index is used

New
- [ ] Create the Supabase project, run `supabase/setup.sql`, migrate, and run the tests' RLS
      checks against it (point `DATABASE_URL` / `MIGRATION_DATABASE_URL` at it)
- [ ] Run the Security Advisor and fix anything it flags
- [ ] Get one real embedding from OpenRouter and one real chat reply through the adapters, then look
      at the `usage_events` rows they produced

## Known limits to fix in later weeks
- Search uses the `simple` text config: exact tokens only, no Arabic stemming or prefix handling
  (e.g. "كوكيز" won't match "الكوكيز"). Week 2: add trigram matching and vector search, merge them
  (reciprocal rank fusion), then measure the gain on your own test questions.
- HNSW indexes filter by tenant *after* the index scan, which can return fewer rows than `LIMIT` for
  small tenants. Measure recall per tenant before trusting it.
- Pick the embedding model with an eval on your own Arabic + English questions, not a leaderboard.
  Candidates: `bge-m3`, `Qwen3-Embedding-0.6B`, EmbeddingGemma.
- No rate limiting, caching, tracing, or queue yet.

## Roadmap
| Weeks | Focus |
|---|---|
| 1-2 | schema, async API, tests, hybrid search |
| 3-4 | ARQ ingestion worker, embeddings, caching, rate limits |
| 5-6 | eval harness + CI quality gate, Langfuse tracing, cost reports |
| 7-8 | deploy, load test (Locust), write-up, optional embedding fine-tune |
