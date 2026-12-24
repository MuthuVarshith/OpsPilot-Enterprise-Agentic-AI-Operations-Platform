"""Local embeddings. Nothing here calls a paid or remote embedding API."""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
import threading
from abc import ABC, abstractmethod
from itertools import pairwise
from typing import Any

from app.core.config import Settings

HASHING_MODEL = "opspilot/hashing-v1"


class Embedder(ABC):
    model: str
    dimension: int

    @abstractmethod
    async def documents(self, texts: list[str]) -> list[list[float]]: ...

    @abstractmethod
    async def query(self, text: str) -> list[float]: ...


class SentenceTransformerEmbedder(Embedder):
    def __init__(self, model: str, dimension: int, query_prefix: str = "") -> None:
        self.model, self.dimension, self._prefix = model, dimension, query_prefix
        self._loaded: Any = None
        self._lock = threading.Lock()

    def _encode(self, texts: list[str]) -> list[list[float]]:
        with self._lock:
            if self._loaded is None:
                from sentence_transformers import SentenceTransformer

                loaded = SentenceTransformer(self.model, device="cpu")
                actual = len(loaded.encode(["dimension check"])[0])
                if actual != self.dimension:
                    raise RuntimeError(
                        f"{self.model} produces {actual} dimensions but EMBEDDING_DIMENSION is {self.dimension}"
                    )
                self._loaded = loaded
            return self._loaded.encode(texts, batch_size=32, normalize_embeddings=True).tolist()

    async def documents(self, texts: list[str]) -> list[list[float]]:
        return await asyncio.to_thread(self._encode, texts) if texts else []

    async def query(self, text: str) -> list[float]:
        return (await asyncio.to_thread(self._encode, [self._prefix + text]))[0]


class HashingEmbedder(Embedder):
    """Hashed word and word-pair counts. Lexical, not semantic: for tests and machines that cannot fetch a model."""

    model = HASHING_MODEL

    def __init__(self, dimension: int = 384) -> None:
        self.dimension = dimension

    def _vector(self, text: str) -> list[float]:
        words = [
            re.sub(r"(ing|ed|es|s)$", "", w) for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2
        ]
        vector = [0.0] * self.dimension
        for token in words + [f"{a} {b}" for a, b in pairwise(words)]:
            digest = hashlib.blake2b(token.encode(), digest_size=8).digest()
            vector[int.from_bytes(digest[:4], "big") % self.dimension] += 1.0 if digest[4] & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in vector)) or 1.0
        return [v / norm for v in vector]

    async def documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    async def query(self, text: str) -> list[float]:
        return self._vector(text)


class EmbedderRegistry:
    """Returns the embedder for a given generation, so the old index stays searchable while a new one is built."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._cache: dict[str, Embedder] = {}

    @property
    def current(self) -> Embedder:
        s = self._settings
        if s.embedding_backend == "hashing":
            return self.get(HASHING_MODEL, s.embedding_dimension)
        return self.get(s.embedding_model, s.embedding_dimension)

    def get(self, model: str, dimension: int) -> Embedder:
        if model not in self._cache:
            if model == HASHING_MODEL:
                self._cache[model] = HashingEmbedder(dimension)
            else:
                prefix = self._settings.embedding_query_prefix if "bge" in model.lower() else ""
                self._cache[model] = SentenceTransformerEmbedder(model, dimension, prefix)
        return self._cache[model]
