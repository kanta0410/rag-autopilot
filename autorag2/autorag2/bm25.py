"""Okapi BM25 over the tokenizer in tokenize.py. No extra package."""
from __future__ import annotations

import math
from collections import Counter

from .tokenize import tokenize, unique

K1 = 1.2
B = 0.75


def term_freqs(chunks: list[dict]) -> list[dict[str, int]]:
    freqs = []
    for chunk in chunks:
        blob = f"{chunk.get('heading') or ''}\n{chunk.get('text') or ''}"
        freqs.append(dict(Counter(tokenize(blob))))
    return freqs


def idf_table(freqs: list[dict[str, int]]) -> tuple[dict[str, float], float]:
    n_docs = len(freqs)
    df: dict[str, int] = {}
    total = 0
    for freq in freqs:
        total += sum(freq.values())
        for token in freq:
            df[token] = df.get(token, 0) + 1
    idf = {}
    for token, count in df.items():
        idf[token] = math.log(1.0 + (n_docs - count + 0.5) / (count + 0.5))
    avgdl = (total / n_docs) if n_docs else 0.0
    return idf, avgdl


def score_chunk(freq: dict[str, int], dl: int, query_terms: list[str], idf: dict[str, float], avgdl: float) -> float:
    if not query_terms or avgdl <= 0:
        return 0.0
    score = 0.0
    for token in unique(query_terms):
        weight = idf.get(token)
        if not weight:
            continue
        freq_t = freq.get(token, 0)
        denom = freq_t + K1 * (1.0 - B + B * dl / avgdl)
        score += weight * (freq_t * (K1 + 1.0)) / denom
    return score
