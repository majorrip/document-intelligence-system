"""Text embeddings for semantic search.

Two providers, chosen with EMBEDDING_PROVIDER:
  * fastembed (used in docker-compose): BAAI/bge-small-en-v1.5, a 384-d neural model run
    locally with ONNX, so no document text leaves the server;
  * local (default, and the automatic fallback when the model cannot be downloaded): a
    dependency-free hashed n-gram embedder (word unigrams,
bigrams and character trigrams projected into a fixed-size vector with the hashing trick).
It needs no model download or external API, runs in microseconds and is good at fuzzy /
partial / misspelt matches, but it does not know synonyms.
Each chunk records which embedder produced it; search only compares like with like.
"""
import hashlib
import logging
import math
import re
from functools import lru_cache

import numpy as np

from .config import get_settings

log = logging.getLogger(__name__)
TOKEN = re.compile(r"[a-z0-9]+")
STOP = {"the", "a", "an", "of", "and", "or", "to", "for", "in", "on", "at", "by", "with", "from", "is", "are", "page"}


class Embedder:
    dim: int
    name: str

    def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError


class HashingEmbedder(Embedder):
    def __init__(self, dim: int):
        self.dim = dim
        self.name = f"hash-ngram-{dim}"

    def _features(self, text: str):
        words = [w for w in TOKEN.findall(text.lower()) if w not in STOP]
        for w in words:
            yield "w:" + w, 1.0
            padded = f"#{w}#"
            for i in range(len(padded) - 2):
                yield "c:" + padded[i:i + 3], 0.35
        for a, b in zip(words, words[1:]):
            yield f"b:{a}_{b}", 0.7

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            counts: dict[int, float] = {}
            for feat, weight in self._features(text):
                h = int.from_bytes(hashlib.blake2b(feat.encode(), digest_size=8).digest(), "little")
                idx, sign = h % self.dim, 1.0 if (h >> 63) & 1 else -1.0
                counts[idx] = counts.get(idx, 0.0) + sign * weight
            v = np.zeros(self.dim, dtype=np.float32)
            for i, c in counts.items():
                v[i] = math.copysign(math.log1p(abs(c)), c)
            n = float(np.linalg.norm(v))
            out.append((v / n).tolist() if n else v.tolist())
        return out


class FastEmbedEmbedder(Embedder):
    """Neural sentence embeddings (BAAI/bge-small-en-v1.5, 384-d, ONNX on CPU) via fastembed."""

    def __init__(self, model: str, dim: int):
        from fastembed import TextEmbedding

        self._m = TextEmbedding(model)
        self.dim, self.name = dim, model

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._m.embed(texts)]


@lru_cache
def get_embedder() -> Embedder:
    s = get_settings()
    if s.embedding_provider == "fastembed":
        try:
            return FastEmbedEmbedder(s.fastembed_model, s.embedding_dim)
        except Exception as e:  # model not downloadable (offline) -> keep working with local embeddings
            log.warning("fastembed unavailable (%s); falling back to hashed n-gram embeddings", e)
    return HashingEmbedder(s.embedding_dim)


def chunk_text(text: str, size: int) -> list[str]:
    """Split on paragraph/line boundaries into ~size-char chunks with a small overlap."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    chunks, cur = [], ""
    for ln in lines:
        if len(cur) + len(ln) + 1 > size and cur:
            chunks.append(cur)
            cur = cur[-150:] + "\n" + ln  # overlap keeps context across the cut
        else:
            cur = f"{cur}\n{ln}" if cur else ln
    if cur.strip():
        chunks.append(cur)
    return chunks
