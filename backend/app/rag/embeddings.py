"""Embedding providers: OpenAI (text-embedding-3-small) and a deterministic offline mock for tests/dev."""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata
from typing import Protocol

from app.config import Settings
from app.telemetry.usage import record_error, record_usage

BATCH_SIZE = 96


class TransientEmbeddingError(Exception):
    """Network/rate-limit problems worth retrying."""


class Embedder(Protocol):
    model_name: str

    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...

    async def aembed_texts(self, texts: list[str]) -> list[list[float]]: ...


def _tokens(text: str) -> list[str]:
    text = unicodedata.normalize("NFKC", text).casefold()
    return re.findall(r"[\w€]+", text)


class MockEmbedder:
    """Feature hashing of word unigrams and bigrams → L2-normalised vector. Similar wording ⇒ similar vectors."""

    def __init__(self, dim: int = 1536, model_name: str = "mock-hash-embedding-v1"):
        self.dim = dim
        self.model_name = model_name

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        words = _tokens(text)
        features = words + [f"{a} {b}" for a, b in zip(words, words[1:], strict=False)]
        for feature in features:
            digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if digest[4] & 1 else -1.0
            vec[index] += sign * (1.0 if " " not in feature else 0.5)
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    async def aembed_texts(self, texts: list[str]) -> list[list[float]]:
        return self.embed_texts(texts)


class OpenAIEmbedder:
    def __init__(self, settings: Settings):
        self.model_name = settings.embedding_model
        self.dim = settings.embedding_dim
        self._api_key = settings.secret("openai_api_key")
        self._client = None
        self._aclient = None

    def _sync(self):
        if self._client is None:
            from openai import OpenAI

            self._client = OpenAI(api_key=self._api_key, timeout=60, max_retries=2)
        return self._client

    def _async(self):
        if self._aclient is None:
            from openai import AsyncOpenAI

            self._aclient = AsyncOpenAI(api_key=self._api_key, timeout=20, max_retries=2)
        return self._aclient

    @staticmethod
    def _translate(exc: Exception) -> Exception:
        import openai

        transient = (
            openai.APIConnectionError,
            openai.APITimeoutError,
            openai.RateLimitError,
            openai.InternalServerError,
        )
        return TransientEmbeddingError(str(exc)) if isinstance(exc, transient) else exc

    def embed_texts(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), BATCH_SIZE):
            try:
                resp = self._sync().embeddings.create(model=self.model_name, input=texts[i : i + BATCH_SIZE])
            except Exception as exc:
                record_error("embed_documents", exc)
                raise self._translate(exc) from exc
            record_usage("embed_documents", resp.usage)
            out.extend(d.embedding for d in sorted(resp.data, key=lambda d: d.index))
        return out

    async def aembed_texts(self, texts: list[str]) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), BATCH_SIZE):
            try:
                resp = await self._async().embeddings.create(model=self.model_name, input=texts[i : i + BATCH_SIZE])
            except Exception as exc:
                record_error("embed_query", exc)
                raise self._translate(exc) from exc
            record_usage("embed_query", resp.usage)
            out.extend(d.embedding for d in sorted(resp.data, key=lambda d: d.index))
        return out


def get_embedder(settings: Settings) -> Embedder:
    if settings.embedding_provider == "openai":
        return OpenAIEmbedder(settings)
    return MockEmbedder(settings.embedding_dim)
