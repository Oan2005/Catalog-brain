"""Provider registry. Built lazily: catalog CRUD must keep working with no LLM key configured,
so a missing key or model only fails the first time something actually needs it."""
from fastapi import Request

from app.config import Settings
from app.providers.base import (
    ChatMessage,
    EmbeddingProvider,
    EmbeddingResult,
    LLMProvider,
    LLMResult,
    ProviderError,
    Reranker,
    Usage,
)

__all__ = [
    "ChatMessage",
    "EmbeddingProvider",
    "EmbeddingResult",
    "LLMProvider",
    "LLMResult",
    "ProviderError",
    "Providers",
    "Reranker",
    "Usage",
    "get_providers",
]


def build_llm(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "fake":
        from app.providers.fake import FakeLLM

        return FakeLLM()
    from app.providers.openrouter import OpenRouterLLM

    return OpenRouterLLM(
        settings.openrouter_api_key,
        settings.llm_model,
        fallback_models=settings.fallback_models,
        base_url=settings.openrouter_base_url,
    )


def build_embedder(settings: Settings) -> EmbeddingProvider:
    if settings.embedding_provider == "fake":
        from app.providers.fake import FakeEmbeddings

        return FakeEmbeddings(dim=settings.embedding_dim)
    if settings.embedding_provider == "local":
        from app.providers.local import LocalEmbeddings

        return LocalEmbeddings(settings.embedding_model, settings.embedding_dim)
    from app.providers.openrouter import OpenRouterEmbeddings

    return OpenRouterEmbeddings(
        settings.openrouter_api_key,
        settings.embedding_model,
        settings.embedding_dim,
        base_url=settings.openrouter_base_url,
    )


class Providers:
    """One LLM and one embedder per process. Pass instances to override them (tests, experiments)."""

    def __init__(
        self,
        settings: Settings,
        *,
        llm: LLMProvider | None = None,
        embedder: EmbeddingProvider | None = None,
    ) -> None:
        self._settings = settings
        self._llm = llm
        self._embedder = embedder

    @property
    def llm(self) -> LLMProvider:
        if self._llm is None:
            self._llm = build_llm(self._settings)
        return self._llm

    @property
    def embedder(self) -> EmbeddingProvider:
        if self._embedder is None:
            self._embedder = build_embedder(self._settings)
        return self._embedder

    async def aclose(self) -> None:
        for provider in (self._llm, self._embedder):
            close = getattr(provider, "aclose", None)
            if close is not None:
                await close()


def get_providers(request: Request) -> Providers:
    """FastAPI dependency: `providers: Providers = Depends(get_providers)`."""
    return request.app.state.providers
