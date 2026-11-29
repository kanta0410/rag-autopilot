"""Hybrid BM25 + dense with RRF, then an optional lexical rerank."""
from __future__ import annotations

import numpy as np

from .bm25 import score_chunk
from .tokenize import contains_code, find_codes, tokenize, unique


def _minmax(pairs: list[tuple[float, int]]) -> dict[int, float]:
    if not pairs:
        return {}
    values = [score for score, _ in pairs]
    low, high = min(values), max(values)
    out = {}
    for score, idx in pairs:
        out[idx] = 0.0 if high <= low else (score - low) / (high - low)
    return out


def _rrf(lists: list[list[int]], k: int) -> list[int]:
    scores: dict[int, float] = {}
    for ranked in lists:
        for rank, idx in enumerate(ranked, start=1):
            scores[idx] = scores.get(idx, 0.0) + 1.0 / (k + rank)
    return sorted(scores, key=lambda idx: (-scores[idx], idx))


def search(index, query: str, cfg, query_vector: np.ndarray | None) -> list[dict]:
    chunks = index["chunks"]
    if not chunks:
        return []
    terms = tokenize(query)
    pool = min(cfg.pool, len(chunks))
    lists = []
    bm25_pairs = []
    if cfg.bm25:
        bm25_pairs = []
        for i, freq in enumerate(index["tfs"]):
            dl = sum(freq.values()) or 1
            bm25_pairs.append((score_chunk(freq, dl, terms, index["idf"], index["avgdl"]), i))
        bm25_pairs.sort(key=lambda item: (-item[0], item[1]))
        lists.append([i for _, i in bm25_pairs[:pool]])
    dense_pairs = []
    if cfg.dense and query_vector is not None and index["vectors"] is not None:
        sims = np.asarray(index["vectors"] @ query_vector, dtype=np.float32)
        order = np.argsort(-sims)
        dense_pairs = [(float(sims[i]), int(i)) for i in order[:pool]]
        lists.append([i for _, i in dense_pairs])
    if not lists:
        return []
    fused = _rrf(lists, cfg.rrf_k)[:pool]
    bm25_n = _minmax(bm25_pairs)
    dense_n = _minmax(dense_pairs)
    query_terms = unique(terms)
    query_codes = find_codes(query)
    ranked = []
    for order, idx in enumerate(fused):
        freq = index["tfs"][idx]
        coverage = 0.0
        if query_terms:
            coverage = sum(1 for token in query_terms if token in freq) / len(query_terms)
        heading = chunks[idx].get("heading") or ""
        heading_hit = 1.0 if any(contains_code(heading, code) for code in query_codes) else 0.0
        if cfg.rerank == "lexical":
            if cfg.dense and cfg.bm25:
                score = 0.30 * bm25_n.get(idx, 0.0) + 0.15 * dense_n.get(idx, 0.0) + 0.15 * coverage + 0.40 * heading_hit
            elif cfg.bm25:
                score = 0.45 * bm25_n.get(idx, 0.0) + 0.15 * coverage + 0.40 * heading_hit
            else:
                score = 0.45 * dense_n.get(idx, 0.0) + 0.15 * coverage + 0.40 * heading_hit
        else:
            score = 1.0 / (order + 1) + 0.2 * heading_hit
        chunk = chunks[idx]
        ranked.append({
            "chunk_id": chunk["id"],
            "source": chunk["source"],
            "heading": chunk["heading"],
            "section": chunk["section"],
            "page": chunk["page"],
            "text": chunk["text"],
            "score": float(score),
            "coverage": float(coverage),
            "bm25": float(bm25_n.get(idx, 0.0)),
            "dense": float(dense_n.get(idx, 0.0)),
        })
    ranked.sort(key=lambda hit: (-hit["score"], hit["chunk_id"]))
    return ranked[:cfg.k]
