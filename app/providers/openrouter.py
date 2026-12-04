"""OpenRouter adapters: chat completions and embeddings over one small HTTP client."""
import asyncio

import httpx

from app.providers.base import ChatMessage, EmbeddingResult, LLMResult, ProviderError, Usage
from app.providers.prefixes import prefixes_for

_RETRY_STATUSES = {429, 500, 502, 503, 504}

_HINTS = {
    401: "check OPENROUTER_API_KEY",
    402: "the account has no credits left (free models also need a non-negative balance)",
    404: "unknown model id: copy it exactly from openrouter.ai/models",
    429: (
        "rate limited. Free (:free) models allow only a small number of requests per day, shared by "
        "all free models, and the counter resets at 00:00 UTC. Retrying will not help until then: "
        "add credits or switch to a paid model"
    ),
}


class _Http:
    """POST JSON with retries. Retries 429/5xx a few times, honouring Retry-After."""

    def __init__(
        self,
        api_key: str,
        base_url: str,
        client: httpx.AsyncClient | None,
        max_retries: int,
        backoff_base: float,
    ) -> None:
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0))
        self._base_url = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        self._max_retries = max_retries
        self._backoff_base = backoff_base

    async def post(self, path: str, payload: dict) -> dict:
        url = f"{self._base_url}{path}"
        for attempt in range(self._max_retries + 1):
            try:
                resp = await self._client.post(url, json=payload, headers=self._headers)
            except httpx.TransportError as exc:
                if attempt == self._max_retries:
                    raise ProviderError(f"OpenRouter unreachable: {exc!r}") from exc
                await asyncio.sleep(self._backoff_base * 2**attempt)
                continue
            if resp.status_code in _RETRY_STATUSES and attempt < self._max_retries:
                await asyncio.sleep(self._delay(resp, attempt))
                continue
            if resp.status_code >= 400:
                hint = _HINTS.get(resp.status_code)
                detail = resp.text[:300]
                raise ProviderError(
                    f"OpenRouter {resp.status_code}: {detail}" + (f" ({hint})" if hint else "")
                )
            data = resp.json()
            if isinstance(data, dict) and data.get("error") and not data.get("choices") and not data.get("data"):
                raise ProviderError(f"OpenRouter error: {str(data['error'])[:300]}")
            return data
        raise ProviderError("unreachable")  # the loop always returns or raises

    def _delay(self, resp: httpx.Response, attempt: int) -> float:
        retry_after = resp.headers.get("retry-after")
        if retry_after:
            try:
                return min(float(retry_after), 30.0)
            except ValueError:
                pass
        return self._backoff_base * 2**attempt

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()


def _require_key(api_key: str | None) -> str:
    if not api_key:
        raise ProviderError("OPENROUTER_API_KEY is not set")
    return api_key


class OpenRouterLLM:
    name = "openrouter"

    def __init__(
        self,
        api_key: str | None,
        model: str | None,
        *,
        fallback_models: list[str] | None = None,
        base_url: str = "https://openrouter.ai/api/v1",
        client: httpx.AsyncClient | None = None,
        max_retries: int = 3,
        backoff_base: float = 1.0,
    ) -> None:
        if not model:
            raise ProviderError("LLM_MODEL is not set: pick a model on openrouter.ai/models")
        self.model = model
        self.fallback_models = list(fallback_models or [])
        self._http = _Http(_require_key(api_key), base_url, client, max_retries, backoff_base)

    async def chat(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float = 0.2,
        max_tokens: int | None = None,
    ) -> LLMResult:
        payload: dict = {
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "temperature": temperature,
        }
        if self.fallback_models:
            payload["models"] = [self.model, *self.fallback_models]  # OpenRouter tries them in order
        else:
            payload["model"] = self.model
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens

        data = await self._http.post("/chat/completions", payload)
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("OpenRouter returned an unexpected response shape") from exc
        usage = data.get("usage") or {}
        cost = usage.get("cost")
        return LLMResult(
            text=text,
            model=data.get("model") or self.model,
            usage=Usage(
                input_tokens=int(usage.get("prompt_tokens") or 0),
                output_tokens=int(usage.get("completion_tokens") or 0),
                cost_usd=float(cost) if cost is not None else None,
            ),
        )

    async def aclose(self) -> None:
        await self._http.aclose()


class OpenRouterEmbeddings:
    name = "openrouter"

    def __init__(
        self,
        api_key: str | None,
        model: str,
        dim: int,
        *,
        base_url: str = "https://openrouter.ai/api/v1",
        client: httpx.AsyncClient | None = None,
        batch_size: int = 64,
        max_retries: int = 3,
        backoff_base: float = 1.0,
    ) -> None:
        self.model = model
        self.dim = dim
        self._batch_size = batch_size
        self._prefixes = prefixes_for(model)
        self._http = _Http(_require_key(api_key), base_url, client, max_retries, backoff_base)

    async def embed_documents(self, texts: list[str]) -> EmbeddingResult:
        return await self._embed([self._prefixes.document + t for t in texts])

    async def embed_query(self, text: str) -> EmbeddingResult:
        return await self._embed([self._prefixes.query + text])

    async def _embed(self, inputs: list[str]) -> EmbeddingResult:
        vectors: list[list[float]] = []
        tokens = 0
        cost: float | None = None
        for start in range(0, len(inputs), self._batch_size):
            batch = inputs[start : start + self._batch_size]
            data = await self._http.post("/embeddings", {"model": self.model, "input": batch})
            try:
                rows = sorted(data["data"], key=lambda r: r.get("index", 0))
                batch_vectors = [list(map(float, r["embedding"])) for r in rows]
            except (KeyError, TypeError) as exc:
                raise ProviderError("OpenRouter returned an unexpected embeddings response") from exc
            if len(batch_vectors) != len(batch):
                raise ProviderError(f"asked for {len(batch)} embeddings, got {len(batch_vectors)}")
            for vec in batch_vectors:
                if len(vec) != self.dim:
                    raise ProviderError(
                        f"{self.model} returned {len(vec)} dimensions but EMBEDDING_DIM is {self.dim}. "
                        "Change EMBEDDING_DIM and the vector(...) columns together, or pick another model."
                    )
            vectors.extend(batch_vectors)
            usage = data.get("usage") or {}
            tokens += int(usage.get("prompt_tokens") or usage.get("total_tokens") or 0)
            if usage.get("cost") is not None:
                cost = (cost or 0.0) + float(usage["cost"])
        return EmbeddingResult(vectors, self.model, Usage(input_tokens=tokens, cost_usd=cost))

    async def aclose(self) -> None:
        await self._http.aclose()
