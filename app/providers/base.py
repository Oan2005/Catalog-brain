"""The contracts the rest of the app codes against.

Services never import OpenRouter or Hugging Face directly: they take an LLMProvider or an
EmbeddingProvider. Swapping a model, or a whole vendor, is then a settings change, and tests
can pass fakes that cost nothing.
"""
from dataclasses import dataclass
from typing import Protocol, runtime_checkable


class ProviderError(RuntimeError):
    """A provider call failed in a way retrying will not fix (bad key, bad model, bad response)."""


@dataclass(frozen=True)
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None  # None = the provider did not report a price


@dataclass(frozen=True)
class ChatMessage:
    role: str  # "system" | "user" | "assistant"
    content: str


@dataclass(frozen=True)
class LLMResult:
    text: str
    model: str  # the model that actually answered (can differ from the requested one on fallback)
    usage: Usage


@dataclass(frozen=True)
class EmbeddingResult:
    vectors: list[list[float]]
    model: str
    usage: Usage


@runtime_checkable
class LLMProvider(Protocol):
    name: str

    async def chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> LLMResult: ...


@runtime_checkable
class EmbeddingProvider(Protocol):
    name: str
    model: str
    dim: int

    async def embed_documents(self, texts: list[str]) -> EmbeddingResult:
        """Embed passages to be stored. Applies the model's document prefix, if it has one."""
        ...

    async def embed_query(self, text: str) -> EmbeddingResult:
        """Embed a shopper's query. Applies the model's query prefix/instruction, if it has one."""
        ...


@runtime_checkable
class Reranker(Protocol):
    name: str

    async def rerank(self, query: str, documents: list[str]) -> list[float]:
        """One relevance score per document, same order. Week 2-3, optional."""
        ...
