"""埋め込み。既定は ruri-v3-30m（256 次元・CPU で動く・Apache-2.0）。

テストと配線の確認用に、モデル不要の HashEmbedder（環境変数 RAGKIT_EMBEDDER=hash）を持つ。
hash は文字3-gram のハッシュ袋なので、意味は取れない（語の重なりだけ）。本番の評価には使わない。
"""
from __future__ import annotations

import hashlib
import os

import numpy as np

MODEL_NAME = "cl-nagoya/ruri-v3-30m"
QUERY_PREFIX = "検索クエリ: "   # ruri v3 の決まりごと
DOC_PREFIX = "検索文書: "
DIM = 256


class RuriEmbedder:
    name = MODEL_NAME

    def __init__(self):
        from sentence_transformers import SentenceTransformer
        self.model = SentenceTransformer(MODEL_NAME, device="cpu")
        get_dim = getattr(self.model, "get_embedding_dimension", None) or self.model.get_sentence_embedding_dimension
        self.dim = int(get_dim())

    def encode_docs(self, texts):
        return self.model.encode([DOC_PREFIX + t for t in texts], normalize_embeddings=True, batch_size=16)

    def encode_query(self, text):
        return self.model.encode([QUERY_PREFIX + text], normalize_embeddings=True)[0]


class HashEmbedder:
    name = "hash-trigram"
    dim = DIM

    def _vec(self, text: str):
        v = np.zeros(self.dim, dtype=np.float32)
        t = "".join(text.split())
        for i in range(max(len(t) - 2, 1)):
            g = t[i:i + 3]
            h = int.from_bytes(hashlib.blake2b(g.encode("utf-8"), digest_size=4).digest(), "little")
            v[h % self.dim] += 1.0 if (h >> 31) & 1 else -1.0
        n = np.linalg.norm(v)
        return v / n if n else v

    def encode_docs(self, texts):
        return np.stack([self._vec(t) for t in texts])

    def encode_query(self, text):
        return self._vec(text)


_cache: dict = {}


def get_embedder(kind: str | None = None):
    kind = kind or os.environ.get("RAGKIT_EMBEDDER", "ruri")
    if kind not in _cache:
        _cache[kind] = HashEmbedder() if kind == "hash" else RuriEmbedder()
    return _cache[kind]
