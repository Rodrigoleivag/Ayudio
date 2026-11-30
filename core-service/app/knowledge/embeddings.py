"""Embedding providers.

* nvidia: NVIDIA NIM (OpenAI-compatible POST /embeddings). Retrieval models distinguish documents
  ("passage") from questions ("query") via `input_type`. Default model baai/bge-m3 (multilingual, 1024-d).
* hash:   deterministic local feature-hashing embedder (no network). Captures lexical similarity only;
          meant for development and tests, not for production quality.
"""

import asyncio
import hashlib
import math
import re
import unicodedata
from typing import Protocol

import httpx

from ..config import get_settings
from ..models import EMBEDDING_DIM


class EmbeddingError(Exception):
    pass


class Embedder(Protocol):
    name: str

    async def embed_documents(self, texts: list[str]) -> list[list[float]]: ...
    async def embed_query(self, text: str) -> list[float]: ...


def normalize(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9ñ$ ]+", " ", t)


class HashEmbedder:
    name = "local-hash-v1"

    def __init__(self, dim: int = EMBEDDING_DIM):
        self.dim = dim

    def _features(self, text: str) -> list[str]:
        words = [w for w in normalize(text).split() if len(w) > 1]
        feats = list(words)
        feats += [f"{a}_{b}" for a, b in zip(words, words[1:], strict=False)]
        for w in words:
            w = f"#{w}#"
            feats += [w[i : i + 4] for i in range(max(1, len(w) - 3))]
        return feats

    def _embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for f in self._features(text):
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
            vec[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    async def embed_documents(self, texts):
        return [self._embed(t) for t in texts]

    async def embed_query(self, text):
        return self._embed(text)


class NvidiaEmbedder:
    def __init__(self) -> None:
        s = get_settings()
        if not s.nvidia_api_key:
            raise EmbeddingError("NVIDIA_API_KEY is required for EMBEDDING_PROVIDER=nvidia")
        self.name = s.embedding_model
        self._url = f"{s.nvidia_base_url.rstrip('/')}/embeddings"
        self._headers = {"Authorization": f"Bearer {s.nvidia_api_key}", "Accept": "application/json"}
        self._batch = 32

    async def _call(self, texts: list[str], input_type: str) -> list[list[float]]:
        body = {
            "model": self.name,
            "input": texts,
            "input_type": input_type,
            "encoding_format": "float",
            "truncate": "END",
        }
        delay = 1.0
        async with httpx.AsyncClient(timeout=60) as http:
            for _ in range(4):
                r = await http.post(self._url, json=body, headers=self._headers)
                if r.status_code == 429 or r.status_code >= 500:  # free tier rate limits: back off
                    await asyncio.sleep(delay)
                    delay *= 2
                    continue
                if r.status_code >= 400:
                    raise EmbeddingError(f"NIM embeddings HTTP {r.status_code}: {r.text[:300]}")
                data = sorted(r.json()["data"], key=lambda d: d["index"])
                vectors = [d["embedding"] for d in data]
                if any(len(v) != EMBEDDING_DIM for v in vectors):
                    raise EmbeddingError(
                        f"Model {self.name} returned {len(vectors[0])} dims; the index expects "
                        f"{EMBEDDING_DIM}. Pick a {EMBEDDING_DIM}-d model or migrate the column."
                    )
                return vectors
        raise EmbeddingError("NIM embeddings: too many retries (rate limited)")

    async def embed_documents(self, texts):
        out: list[list[float]] = []
        for i in range(0, len(texts), self._batch):
            out += await self._call(texts[i : i + self._batch], "passage")
        return out

    async def embed_query(self, text):
        return (await self._call([text], "query"))[0]


_instance: Embedder | None = None


def get_embedder() -> Embedder:
    global _instance
    if _instance is None:
        _instance = NvidiaEmbedder() if get_settings().embedding_provider == "nvidia" else HashEmbedder()
    return _instance


def reset_embedder() -> None:
    global _instance
    _instance = None
