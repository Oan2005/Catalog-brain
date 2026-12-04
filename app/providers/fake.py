"""Deterministic, free, offline providers for tests and for running the app with no API key."""
import hashlib
import math
import re

from app.providers.base import ChatMessage, EmbeddingResult, LLMResult, Usage

_TOKEN = re.compile(r"\w+", re.UNICODE)


def _vector(text: str, dim: int) -> list[float]:
    """Bag-of-words hashed into `dim` buckets, L2-normalised. Texts sharing words end up close,
    which is enough to test ranking code without a real model."""
    vec = [0.0] * dim
    for token in _TOKEN.findall(text.lower()):
        bucket = int.from_bytes(hashlib.sha256(token.encode()).digest()[:4], "big") % dim
        vec[bucket] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


class FakeEmbeddings:
    name = "fake"

    def __init__(self, dim: int = 1024, model: str = "fake-hash-embedding") -> None:
        self.dim = dim
        self.model = model

    async def embed_documents(self, texts: list[str]) -> EmbeddingResult:
        tokens = sum(len(_TOKEN.findall(t)) for t in texts)
        return EmbeddingResult([_vector(t, self.dim) for t in texts], self.model, Usage(input_tokens=tokens))

    async def embed_query(self, text: str) -> EmbeddingResult:
        return await self.embed_documents([text])


class FakeLLM:
    name = "fake"

    def __init__(self, reply: str | None = None, model: str = "fake-llm") -> None:
        self.reply = reply
        self.model = model
        self.calls: list[list[ChatMessage]] = []

    async def chat(
        self, messages: list[ChatMessage], *, temperature: float = 0.2, max_tokens: int | None = None
    ) -> LLMResult:
        self.calls.append(messages)
        text = self.reply if self.reply is not None else f"[fake] {messages[-1].content[:200]}"
        usage = Usage(
            input_tokens=sum(len(_TOKEN.findall(m.content)) for m in messages),
            output_tokens=len(_TOKEN.findall(text)),
        )
        return LLMResult(text=text, model=self.model, usage=usage)
