"""Provider tests. No database and no network: HTTP is faked with httpx.MockTransport."""
import json
import math

import httpx
import pytest

from app.config import Settings
from app.providers import ChatMessage, ProviderError, Providers
from app.providers.fake import FakeEmbeddings, FakeLLM
from app.providers.openrouter import OpenRouterEmbeddings, OpenRouterLLM
from app.providers.prefixes import prefixes_for


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def client_for(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def embeddings_response(vectors, tokens=7):
    data = [{"index": i, "embedding": v} for i, v in enumerate(vectors)]
    return httpx.Response(200, json={"data": data, "usage": {"prompt_tokens": tokens}})


# ---- fakes -------------------------------------------------------------------------------------


async def test_fake_embeddings_are_deterministic_and_normalised():
    emb = FakeEmbeddings(dim=64)
    first = (await emb.embed_documents(["date maamoul box"])).vectors[0]
    again = (await emb.embed_documents(["date maamoul box"])).vectors[0]
    assert first == again
    assert len(first) == 64
    assert math.isclose(math.sqrt(sum(x * x for x in first)), 1.0, rel_tol=1e-9)


async def test_fake_embeddings_rank_shared_words_higher():
    emb = FakeEmbeddings(dim=256)
    query = (await emb.embed_query("date maamoul")).vectors[0]
    close = (await emb.embed_documents(["date maamoul box of 12"])).vectors[0]
    far = (await emb.embed_documents(["dark chocolate cake"])).vectors[0]
    assert cosine(query, close) > cosine(query, far)


async def test_fake_llm_records_calls():
    llm = FakeLLM(reply="ok")
    result = await llm.chat([ChatMessage("user", "hello there")])
    assert result.text == "ok"
    assert len(llm.calls) == 1


# ---- prefixes ----------------------------------------------------------------------------------


def test_prefixes():
    qwen = prefixes_for("qwen/qwen3-embedding-0.6b")
    assert qwen.query.startswith("Instruct:") and qwen.query.endswith("Query:")
    assert qwen.document == ""
    e5 = prefixes_for("intfloat/multilingual-e5-large")
    assert (e5.query, e5.document) == ("query: ", "passage: ")
    assert prefixes_for("BAAI/bge-m3").query == ""
    assert prefixes_for("some/unknown-model").query == ""


# ---- OpenRouter embeddings ---------------------------------------------------------------------


async def test_embeddings_batch_sort_and_prefix():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append(body)
        # return rows out of order: the adapter must sort by index
        vecs = [[float(i), 0.0, 0.0, 0.0] for i, _ in enumerate(body["input"])]
        rows = [{"index": i, "embedding": v} for i, v in enumerate(vecs)][::-1]
        return httpx.Response(200, json={"data": rows, "usage": {"prompt_tokens": 5}})

    emb = OpenRouterEmbeddings(
        "key", "qwen/qwen3-embedding-0.6b", 4, client=client_for(handler), batch_size=2, backoff_base=0
    )
    result = await emb.embed_documents(["a", "b", "c"])
    assert [len(b["input"]) for b in seen] == [2, 1]  # three texts, batches of two
    assert seen[0]["input"] == ["a", "b"]  # documents get no prefix for Qwen3
    assert result.vectors[0][0] == 0.0 and result.vectors[1][0] == 1.0  # order restored
    assert result.usage.input_tokens == 10  # summed over both batches

    await emb.embed_query("cookies")
    assert seen[-1]["input"][0].startswith("Instruct:")
    assert seen[-1]["input"][0].endswith("Query:cookies")


async def test_embeddings_dimension_mismatch_is_a_clear_error():
    def handler(request):
        return embeddings_response([[0.1, 0.2, 0.3]])

    emb = OpenRouterEmbeddings("key", "x/y", 4, client=client_for(handler), backoff_base=0)
    with pytest.raises(ProviderError, match="EMBEDDING_DIM"):
        await emb.embed_documents(["a"])


async def test_retries_429_then_succeeds():
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"retry-after": "0"}, text="slow down")
        return embeddings_response([[0.1, 0.2, 0.3, 0.4]])

    emb = OpenRouterEmbeddings("key", "x/y", 4, client=client_for(handler), backoff_base=0)
    result = await emb.embed_documents(["a"])
    assert calls["n"] == 2
    assert len(result.vectors) == 1


async def test_exhausted_429_explains_free_model_limits():
    def handler(request):
        return httpx.Response(429, text="rate limited")

    llm = OpenRouterLLM("key", "some/model:free", client=client_for(handler), max_retries=1, backoff_base=0)
    with pytest.raises(ProviderError, match="UTC"):
        await llm.chat([ChatMessage("user", "hi")])


# ---- OpenRouter LLM ----------------------------------------------------------------------------


async def test_llm_parses_usage_and_sends_fallbacks():
    seen = {}

    def handler(request):
        seen.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "model": "b/backup",
                "choices": [{"message": {"content": "answer"}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 3, "cost": 0.0002},
            },
        )

    llm = OpenRouterLLM(
        "key", "a/primary", fallback_models=["b/backup"], client=client_for(handler), backoff_base=0
    )
    result = await llm.chat([ChatMessage("system", "be brief"), ChatMessage("user", "hi")], max_tokens=50)
    assert seen["models"] == ["a/primary", "b/backup"] and "model" not in seen
    assert seen["max_tokens"] == 50
    assert result.text == "answer"
    assert result.model == "b/backup"  # the model that actually answered
    assert (result.usage.input_tokens, result.usage.output_tokens, result.usage.cost_usd) == (12, 3, 0.0002)


async def test_llm_without_reported_cost_has_no_cost():
    def handler(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}], "usage": {}})

    llm = OpenRouterLLM("key", "a/b", client=client_for(handler), backoff_base=0)
    assert (await llm.chat([ChatMessage("user", "hi")])).usage.cost_usd is None


def test_llm_needs_model_and_key():
    with pytest.raises(ProviderError, match="LLM_MODEL"):
        OpenRouterLLM("key", None)
    with pytest.raises(ProviderError, match="OPENROUTER_API_KEY"):
        OpenRouterLLM(None, "a/b")


# ---- registry ----------------------------------------------------------------------------------


def settings(**overrides) -> Settings:
    base = {"database_url": "x", "migration_database_url": "y"}
    return Settings(_env_file=None, **{**base, **overrides})


def test_registry_builds_lazily_so_missing_keys_do_not_break_startup():
    providers = Providers(settings(llm_provider="openrouter", llm_model=None, openrouter_api_key=None))
    # constructing the registry is fine; only touching the LLM fails
    with pytest.raises(ProviderError):
        _ = providers.llm


def test_registry_uses_fakes_when_configured():
    providers = Providers(settings(llm_provider="fake", embedding_provider="fake", embedding_dim=32))
    assert isinstance(providers.llm, FakeLLM)
    assert isinstance(providers.embedder, FakeEmbeddings)
    assert providers.embedder.dim == 32
