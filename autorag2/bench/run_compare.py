"""Compare AutoRAG2 variants and any optional frameworks that import."""
from __future__ import annotations

import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from autorag2.chunking import read_docs  # noqa: E402
from autorag2.cli import evaluate_index  # noqa: E402
from autorag2.config import load_config  # noqa: E402
from autorag2.embed import load_embedder  # noqa: E402
from autorag2.memory import peak_rss_mb, rss_mb  # noqa: E402
from autorag2.metrics import char_f1, keywords_ok, mrr, percentile, recall_all, recall_any  # noqa: E402
from autorag2.pipeline import answer_question, build_memory_index  # noqa: E402
from autorag2.reader import compose_answer  # noqa: E402


def _idf_from_docs(docs) -> dict:
    from autorag2.bm25 import idf_table
    from autorag2.tokenize import tokenize

    freqs = [dict(Counter(tokenize(text))) for _, text in docs]
    idf, _avg = idf_table(freqs)
    return idf


def load_questions(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            rows.append(json.loads(line))
    return rows


def slim(summary: dict) -> dict:
    keep = (
        "n", "keyword_em", "char_f1", "recall_all_at_k", "recall_any_at_k", "mrr",
        "refuse_accuracy", "latency_p50_sec", "latency_p95_sec", "wall_sec", "index_sec",
        "rss_mb", "notes", "error",
    )
    return {key: summary.get(key) for key in keep if key in summary}


def run_variant(name: str, cfg, docs, questions, embedder=None) -> dict:
    rss_before = rss_mb()
    started = time.perf_counter()
    try:
        index = build_memory_index(docs, cfg, embedder)
        index_sec = time.perf_counter() - started
        wall = time.perf_counter()
        summary = evaluate_index(index, questions, cfg)
        summary["wall_sec"] = round(time.perf_counter() - wall, 3)
        summary["index_sec"] = round(index_sec, 3)
        summary["rss_mb"] = round(max(rss_mb(), rss_before), 1)
        summary["peak_rss_mb"] = round(peak_rss_mb(), 1)
        summary["n_chunks"] = len(index["chunks"])
        summary["embedder"] = index["embedder_name"]
        summary["rows"] = [
            {k: row[k] for k in row if k in ("id", "keyword_ok", "f1", "recall_all", "recall_any", "mrr", "refuse_ok", "reason", "sec")}
            for row in summary["rows"]
        ]
        return summary
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {exc}"}


def score_hits(questions, retrieve_fn) -> dict:
    rows = []
    latencies = []
    for item in questions:
        started = time.perf_counter()
        hits = retrieve_fn(item["q"])
        elapsed = time.perf_counter() - started
        latencies.append(elapsed)
        expect = bool(item.get("expect_refuse"))
        # Reuse the extractive reader so answer scores track retrieval, not a paid model.
        from autorag2.config import Config
        cfg = Config(query_rewrite=False, aliases={})
        # Code presence is judged on the retrieved set plus a caller-supplied corpus flag via hit text join.
        corpus_blob = "\n".join(hit.get("text", "") for hit in hits)

        def has_code(code: str, blob=corpus_blob) -> bool:
            from autorag2.tokenize import contains_code
            return contains_code(blob, code)

        # Unknown-code refusal needs the whole corpus. The caller puts it on the function.
        has_code.corpus = getattr(retrieve_fn, "corpus_text", corpus_blob)

        def corpus_has(code: str) -> bool:
            from autorag2.tokenize import contains_code
            return contains_code(getattr(retrieve_fn, "corpus_text", ""), code)

        out = compose_answer(item["q"], hits, cfg, corpus_has, getattr(retrieve_fn, "idf", None))
        row = {"id": item.get("id"), "sec": round(elapsed, 4), "refused": out["refused"]}
        if expect:
            row["refuse_ok"] = bool(out["refused"])
        else:
            row["keyword_ok"] = keywords_ok(out["answer"], item.get("keywords") or [])
            row["f1"] = char_f1(out["answer"], item.get("reference") or "")
            row["recall_all"] = recall_all(hits, item.get("gold") or [], 5)
            row["recall_any"] = recall_any(hits, item.get("gold") or [], 5)
            row["mrr"] = mrr(hits, item.get("gold") or [])
        rows.append(row)

    def mean(key, subset):
        vals = [row[key] for row in subset if row.get(key) is not None]
        return (sum(vals) / len(vals)) if vals else None

    answered = [row for row in rows if "keyword_ok" in row]
    refused = [row for row in rows if "refuse_ok" in row]
    return {
        "n": len(rows),
        "keyword_em": mean("keyword_ok", answered),
        "char_f1": mean("f1", answered),
        "recall_all_at_k": mean("recall_all", answered),
        "recall_any_at_k": mean("recall_any", answered),
        "mrr": mean("mrr", answered),
        "refuse_accuracy": mean("refuse_ok", refused),
        "latency_p50_sec": percentile(latencies, 50),
        "latency_p95_sec": percentile(latencies, 95),
        "rows": rows,
    }


def try_haystack(docs, questions) -> dict:
    started = time.perf_counter()
    try:
        from haystack import Document
        from haystack.components.retrievers.in_memory import InMemoryBM25Retriever
        from haystack.document_stores.in_memory import InMemoryDocumentStore
    except Exception as exc:  # noqa: BLE001
        return {"error": f"import: {type(exc).__name__}: {exc}"}
    store = InMemoryDocumentStore()
    documents = [Document(content=text, meta={"source": name, "heading": ""}) for name, text in docs]
    store.write_documents(documents)
    retriever = InMemoryBM25Retriever(document_store=store, top_k=5)
    corpus_text = "\n".join(text for _, text in docs)

    def retrieve(question: str):
        result = retriever.run(query=question)
        hits = []
        for doc in result.get("documents") or []:
            hits.append({
                "source": (doc.meta or {}).get("source", ""),
                "heading": "",
                "page": None,
                "text": doc.content or "",
                "chunk_id": doc.id,
            })
        return hits

    retrieve.corpus_text = corpus_text
    retrieve.idf = _idf_from_docs(docs)
    summary = score_hits(questions, retrieve)
    summary["index_sec"] = round(time.perf_counter() - started, 3)
    summary["notes"] = "Haystack InMemoryBM25, one document per file, default tokenizer, top_k=5"
    summary["rss_mb"] = round(rss_mb(), 1)
    return summary


def try_llamaindex(docs, questions) -> dict:
    started = time.perf_counter()
    try:
        from llama_index.core.schema import TextNode
        from llama_index.retrievers.bm25 import BM25Retriever
    except Exception as exc:  # noqa: BLE001
        return {"error": f"import: {type(exc).__name__}: {exc}"}
    nodes = [TextNode(text=text, metadata={"source": name, "heading": ""}) for name, text in docs]
    retriever = BM25Retriever.from_defaults(nodes=nodes, similarity_top_k=5)
    corpus_text = "\n".join(text for _, text in docs)

    def retrieve(question: str):
        hits = []
        for node in retriever.retrieve(question):
            meta = node.node.metadata or {}
            hits.append({
                "source": meta.get("source", ""),
                "heading": meta.get("heading", ""),
                "page": None,
                "text": node.node.get_content(),
                "chunk_id": node.node.node_id,
            })
        return hits

    retrieve.corpus_text = corpus_text
    retrieve.idf = _idf_from_docs(docs)
    summary = score_hits(questions, retrieve)
    summary["index_sec"] = round(time.perf_counter() - started, 3)
    summary["notes"] = "LlamaIndex BM25Retriever, one node per file, default tokenizer, top_k=5"
    summary["rss_mb"] = round(rss_mb(), 1)
    return summary


def main() -> int:
    bench = Path(__file__).resolve().parent
    cfg = load_config(bench / "config.yaml")
    docs, warnings = read_docs(bench / "corpus", cfg)
    questions = load_questions(bench / "questions.jsonl")
    report = {"warnings": warnings, "n_docs": len(docs), "n_questions": len(questions), "variants": {}}
    load_started = time.perf_counter()
    embedder = load_embedder(cfg)
    report["model_load_sec"] = round(time.perf_counter() - load_started, 3)
    report["model_rss_mb"] = round(rss_mb(), 1)
    report["model_peak_rss_mb"] = round(peak_rss_mb(), 1)
    specs = {
        "ar2_hybrid_lexical_rewrite": cfg,
        "ar2_bm25_only": cfg.replaced(dense=False),
        "ar2_dense_only": cfg.replaced(bm25=False, rerank="lexical"),
        "ar2_hybrid_no_rerank": cfg.replaced(rerank="off"),
        "ar2_hybrid_no_rewrite": cfg.replaced(query_rewrite=False, aliases={}),
        "ar2_fixed_hybrid": cfg.replaced(chunk_mode="fixed"),
    }
    for name, spec in specs.items():
        print("RUN", name, flush=True)
        use = embedder if spec.dense and spec.embedder_backend == "onnx" else None
        report["variants"][name] = run_variant(name, spec, docs, questions, use)
        row = report["variants"][name]
        print(" ", {k: row.get(k) for k in ("keyword_em", "recall_all_at_k", "mrr", "refuse_accuracy", "index_sec", "latency_p50_sec", "error")}, flush=True)
    hash_cfg = cfg.replaced(embedder_backend="hash")
    print("RUN ar2_hash_hybrid", flush=True)
    report["variants"]["ar2_hash_hybrid"] = run_variant("ar2_hash_hybrid", hash_cfg, docs, questions, None)
    report["peak_after_autorag2_mb"] = round(peak_rss_mb(), 1)
    print("RUN haystack", flush=True)
    report["variants"]["haystack_bm25_raw"] = try_haystack(docs, questions)
    print("RUN llamaindex", flush=True)
    report["variants"]["llamaindex_bm25_raw"] = try_llamaindex(docs, questions)
    report["process_peak_rss_mb"] = round(peak_rss_mb(), 1)
    out = bench / "last_metrics.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print("WROTE", out.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
