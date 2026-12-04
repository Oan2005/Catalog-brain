"""Run an open embedding model on this machine with sentence-transformers.

Optional: `pip install -e ".[local]"`. It pulls in PyTorch, which makes the Docker image several
GB bigger and CPU inference slower than an API call, so the default deployment uses the API. Use this
to compare models offline (bge-m3, Qwen3-Embedding-0.6B, EmbeddingGemma ...) on your own test set.
"""
import asyncio
import math

from app.providers.base import EmbeddingResult, ProviderError, Usage
from app.providers.prefixes import prefixes_for


class LocalEmbeddings:
    name = "local"

    def __init__(
        self,
        model: str,
        dim: int,
        *,
        device: str | None = None,
        batch_size: int = 32,
        allow_truncate: bool = False,
    ) -> None:
        self.model = model
        self.dim = dim
        self._device = device
        self._batch_size = batch_size
        # Only safe for Matryoshka models (Qwen3-Embedding, EmbeddingGemma): shortening the vector
        # of any other model quietly wrecks retrieval quality.
        self._allow_truncate = allow_truncate
        self._prefixes = prefixes_for(model)
        self._st = None
        self._gate = asyncio.Semaphore(1)  # one encode at a time: the model object is not thread-safe

    def _load(self):
        if self._st is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise ProviderError('install the local extra: pip install -e ".[local]"') from exc
            self._st = SentenceTransformer(self.model, device=self._device)
        return self._st

    def _encode(self, texts: list[str]) -> list[list[float]]:
        model = self._load()
        vectors = model.encode(
            texts, batch_size=self._batch_size, normalize_embeddings=True, convert_to_numpy=True
        )
        out: list[list[float]] = []
        for vec in vectors:
            row = [float(x) for x in vec]
            if len(row) < self.dim:
                raise ProviderError(
                    f"{self.model} produces {len(row)} dimensions, fewer than EMBEDDING_DIM={self.dim}. "
                    "Change EMBEDDING_DIM and the vector(...) columns together."
                )
            if len(row) > self.dim:
                if not self._allow_truncate:
                    raise ProviderError(
                        f"{self.model} produces {len(row)} dimensions but EMBEDDING_DIM is {self.dim}"
                    )
                row = row[: self.dim]
                norm = math.sqrt(sum(x * x for x in row)) or 1.0
                row = [x / norm for x in row]
            out.append(row)
        return out

    async def _embed(self, texts: list[str]) -> EmbeddingResult:
        async with self._gate:
            vectors = await asyncio.to_thread(self._encode, texts)
        return EmbeddingResult(vectors, self.model, Usage(cost_usd=0.0))

    async def embed_documents(self, texts: list[str]) -> EmbeddingResult:
        return await self._embed([self._prefixes.document + t for t in texts])

    async def embed_query(self, text: str) -> EmbeddingResult:
        return await self._embed([self._prefixes.query + text])
