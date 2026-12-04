"""Query/document formatting that embedding models were trained with.

Forgetting these is a classic silent quality bug: the model still returns vectors, they are just
worse. Keyed by a lower-cased fragment of the model id; the first match wins. Unknown models get
no prefix. Check the model card before adding one.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Prefixes:
    query: str = ""
    document: str = ""


_QWEN_TASK = "Given a shopper's search query or question, retrieve relevant products or shop policy passages"

# (substring of the model id, prefixes)
_PRESETS: list[tuple[str, Prefixes]] = [
    # Qwen3-Embedding is instruction-aware: instruct on the query, plain documents.
    ("qwen3-embedding", Prefixes(query=f"Instruct: {_QWEN_TASK}\nQuery:")),
    # E5 family: "query: " / "passage: ".
    ("multilingual-e5", Prefixes(query="query: ", document="passage: ")),
    # EmbeddingGemma: task-prefixed prompts (title "none" when a document has no title).
    ("embeddinggemma", Prefixes(query="task: search result | query: ", document="title: none | text: ")),
    # bge-m3 needs no prefix.
    ("bge-m3", Prefixes()),
]


def prefixes_for(model: str) -> Prefixes:
    needle = model.lower()
    for fragment, prefixes in _PRESETS:
        if fragment in needle:
            return prefixes
    return Prefixes()
