"""Index files: chunks.jsonl, bm25 stats, optional vectors. Paths stored are relative."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .bm25 import idf_table, term_freqs


def build_stats(chunks: list[dict]) -> tuple[list[dict], dict[str, float], float]:
    freqs = term_freqs(chunks)
    idf, avgdl = idf_table(freqs)
    return freqs, idf, avgdl


def save_index(path, chunks: list[dict], idf: dict, avgdl: float, vectors: np.ndarray | None, embedder_name: str) -> None:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    with (path / "chunks.jsonl").open("w", encoding="utf-8", newline="\n") as handle:
        for chunk in chunks:
            handle.write(json.dumps(chunk, ensure_ascii=False) + "\n")
    meta = {
        "version": 1,
        "embedder": embedder_name,
        "avgdl": avgdl,
        "n_chunks": len(chunks),
        "dim": int(vectors.shape[1]) if vectors is not None and len(vectors) else 0,
        "idf": idf,
    }
    (path / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8", newline="\n")
    if vectors is not None:
        np.save(path / "vectors.npy", np.asarray(vectors, dtype=np.float32))


def load_index(path):
    path = Path(path)
    meta = json.loads((path / "meta.json").read_text(encoding="utf-8"))
    chunks = []
    with (path / "chunks.jsonl").open(encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                chunks.append(json.loads(line))
    vectors = None
    vector_path = path / "vectors.npy"
    if vector_path.exists():
        vectors = np.load(vector_path, mmap_mode="r")
    return chunks, meta, vectors
