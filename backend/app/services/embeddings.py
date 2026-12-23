"""Text embeddings behind one small interface.

`FastEmbedEmbedder` runs a real sentence-embedding model locally on CPU (ONNX),
so semantic search works with no API key. `HashEmbedder` is a dependency-free
stand-in for tests: deterministic, instant, and still places texts that share
vocabulary close together.
"""

import asyncio
import hashlib
import math
from collections import Counter
from functools import lru_cache
from typing import Protocol

from app.config import Settings, get_settings
from app.services.text import content_words


class Embedder(Protocol):
    name: str
    dim: int
    # Cosine similarities are not comparable between models (each spreads its
    # scores differently), so the cut-offs live with the model.
    relevance_floor: float  # query to paper: below this, not worth returning
    similar_floor: float  # paper to paper: above this, clearly about the same thing

    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    async def embed_query(self, text: str) -> list[float]: ...


class FastEmbedEmbedder:
    def __init__(self, model_name: str, dim: int):
        self.name = model_name
        self.dim = dim
        # Measured for bge-small on the demo archive: off-topic queries peak near
        # 0.58 and on-topic papers start around 0.65; papers from different
        # subfields sit at 0.6-0.7 from each other and closely related ones at 0.8+.
        self.relevance_floor = 0.62
        self.similar_floor = 0.8
        self._model = None
        self._lock = asyncio.Lock()

    async def _get_model(self):
        # Loading the ONNX session takes about a second, so do it once, off the event loop.
        async with self._lock:
            if self._model is None:
                from fastembed import TextEmbedding

                self._model = await asyncio.to_thread(TextEmbedding, self.name)
        return self._model

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        model = await self._get_model()
        vectors = await asyncio.to_thread(lambda: list(model.passage_embed(texts)))
        return [v.tolist() for v in vectors]

    async def embed_query(self, text: str) -> list[float]:
        model = await self._get_model()
        vectors = await asyncio.to_thread(lambda: list(model.query_embed(text)))
        return vectors[0].tolist()


class HashEmbedder:
    """Feature hashing over words and adjacent word pairs, L2-normalised."""

    def __init__(self, dim: int):
        self.name = "hash"
        self.dim = dim
        self.relevance_floor = 0.02
        self.similar_floor = 0.12

    def _embed(self, text: str) -> list[float]:
        tokens = content_words(text)
        features = Counter(tokens)
        features.update(f"{a} {b}" for a, b in zip(tokens, tokens[1:], strict=False))
        vector = [0.0] * self.dim
        for feature, count in features.items():
            digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[index] += sign * (1.0 + math.log(count))
        norm = math.sqrt(sum(x * x for x in vector))
        if norm == 0:
            # Nothing but stopwords: return a fixed unit vector rather than zeros,
            # because cosine distance is undefined for the zero vector.
            vector[0] = 1.0
            return vector
        return [x / norm for x in vector]

    async def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    async def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


def build_embedder(settings: Settings) -> Embedder:
    if settings.embedding_provider == "hash":
        return HashEmbedder(settings.embedding_dim)
    return FastEmbedEmbedder(settings.embedding_model, settings.embedding_dim)


@lru_cache
def get_embedder() -> Embedder:
    return build_embedder(get_settings())


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0
