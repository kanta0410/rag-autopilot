"""Index documents and answer one question."""
from __future__ import annotations

from .chunking import chunk_document
from .config import Config, assert_runtime
from .embed import load_embedder
from .reader import compose_answer
from .retrieve import search
from .rewrite import rewrite_query
from .store import build_stats, load_index, save_index
from .tokenize import contains_code


def build_memory_index(docs: list[tuple[str, str]], cfg: Config, embedder=None) -> dict:
    assert_runtime(cfg)
    chunks = []
    for source, text in docs:
        chunks.extend(chunk_document(source, text, cfg))
    freqs, idf, avgdl = build_stats(chunks)
    vectors = None
    name = "none"
    if cfg.dense:
        if embedder is None:
            embedder = load_embedder(cfg)
        name = embedder.name
        texts = [f"{chunk['heading']}\n{chunk['text']}" for chunk in chunks]
        vectors = embedder.encode_docs(texts) if texts else None
    return {
        "chunks": chunks,
        "tfs": freqs,
        "idf": idf,
        "avgdl": avgdl,
        "vectors": vectors,
        "embedder_name": name,
        "embedder": embedder,
    }


def save_memory_index(index: dict, path) -> None:
    save_index(path, index["chunks"], index["idf"], index["avgdl"], index["vectors"], index["embedder_name"])


def open_index(path, cfg: Config, embedder=None) -> dict:
    chunks, meta, vectors = load_index(path)
    freqs, idf, avgdl = build_stats(chunks)
    if cfg.dense and vectors is not None and embedder is None:
        embedder = load_embedder(cfg)
        saved = meta.get("embedder") or ""
        if saved and saved not in (embedder.name, "none"):
            raise RuntimeError("インデックスの埋め込みと設定が違います。index と同じ backend で開いてください。")
    return {
        "chunks": chunks,
        "tfs": freqs,
        "idf": idf or meta.get("idf") or {},
        "avgdl": avgdl or float(meta.get("avgdl") or 0.0),
        "vectors": vectors,
        "embedder_name": meta.get("embedder") or "",
        "embedder": embedder,
    }


def corpus_has_code(index: dict, code: str) -> bool:
    for chunk in index["chunks"]:
        blob = f"{chunk.get('heading') or ''}\n{chunk.get('text') or ''}"
        if contains_code(blob, code):
            return True
    return False


def answer_question(index: dict, question: str, cfg: Config) -> dict:
    assert_runtime(cfg)
    rewritten = rewrite_query(question, cfg.aliases, cfg.query_rewrite)
    vector = None
    if cfg.dense and index.get("vectors") is not None:
        embedder = index.get("embedder")
        if embedder is None:
            embedder = load_embedder(cfg)
            index["embedder"] = embedder
        vector = embedder.encode_query(rewritten)
    hits = search(index, rewritten, cfg, vector)
    out = compose_answer(question, hits, cfg, lambda code: corpus_has_code(index, code), index.get("idf") or {})
    out["question"] = question
    out["rewritten"] = rewritten
    out["hits"] = [{k: hit[k] for k in ("chunk_id", "source", "heading", "page", "score")} for hit in hits]
    return out
