"""Command line: index, ask, eval."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import __version__
from .chunking import read_docs
from .config import assert_runtime, load_config
from .metrics import char_f1, keywords_ok, mrr, percentile, recall_all, recall_any
from .pipeline import answer_question, build_memory_index, open_index, save_memory_index


def _utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            try:
                reconfigure(encoding="utf-8")
            except Exception:
                pass


def _print_warnings(warnings: list[str]) -> None:
    for warning in warnings:
        print(f"警告: {warning}", file=sys.stderr)


def cmd_index(args) -> int:
    cfg = load_config(args.config)
    if args.backend:
        cfg = cfg.replaced(embedder_backend=args.backend)
    if args.no_dense:
        cfg = cfg.replaced(dense=False)
    assert_runtime(cfg)
    _print_warnings(cfg.warnings)
    docs, warnings = read_docs(args.docs, cfg)
    _print_warnings(warnings)
    if not docs:
        print("読めた資料が 0 件です。.md または .txt を置いてください。", file=sys.stderr)
        return 2
    started = time.perf_counter()
    index = build_memory_index(docs, cfg)
    save_memory_index(index, args.out)
    elapsed = time.perf_counter() - started
    print(f"chunks={len(index['chunks'])} embedder={index['embedder_name']} sec={elapsed:.2f} out={args.out}")
    return 0


def _load_for_ask(args, cfg):
    if args.backend:
        cfg = cfg.replaced(embedder_backend=args.backend)
    if args.no_dense:
        cfg = cfg.replaced(dense=False)
    index = open_index(args.index, cfg)
    return cfg, index


def cmd_ask(args) -> int:
    cfg = load_config(args.config)
    cfg, index = _load_for_ask(args, cfg)
    _print_warnings(cfg.warnings)
    started = time.perf_counter()
    result = answer_question(index, args.question, cfg)
    result["sec"] = round(time.perf_counter() - started, 3)
    if args.json:
        print(json.dumps({k: v for k, v in result.items() if k != "hits" or args.verbose}, ensure_ascii=False))
        return 0
    print(result["answer"])
    if result["citations"]:
        for cite in result["citations"]:
            print(f"出典: {cite['source']} / {cite['heading']} / p.{cite['page']}")
    return 0


def _load_questions(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        rows.append(json.loads(line))
    return rows


def evaluate_index(index, questions: list[dict], cfg) -> dict:
    rows = []
    latencies = []
    for item in questions:
        started = time.perf_counter()
        result = answer_question(index, item["q"], cfg)
        elapsed = time.perf_counter() - started
        latencies.append(elapsed)
        expect_refuse = bool(item.get("expect_refuse"))
        hits_for_gold = []
        # Gold checks need heading text, so recover it from the index chunks.
        by_id = {chunk["id"]: chunk for chunk in index["chunks"]}
        for hit in result["hits"]:
            chunk = by_id.get(hit["chunk_id"], {})
            hits_for_gold.append({**hit, "text": chunk.get("text", ""), "heading": chunk.get("heading", hit.get("heading", ""))})
        golds = item.get("gold") or []
        refused = bool(result["refused"])
        row = {
            "id": item.get("id"),
            "sec": round(elapsed, 4),
            "refused": refused,
            "reason": result.get("reason"),
        }
        if expect_refuse:
            row["refuse_ok"] = refused
        else:
            row["keyword_ok"] = keywords_ok(result["answer"], item.get("keywords") or [])
            row["f1"] = char_f1(result["answer"], item.get("reference") or "")
            row["recall_all"] = recall_all(hits_for_gold, golds, cfg.k)
            row["recall_any"] = recall_any(hits_for_gold, golds, cfg.k)
            row["mrr"] = mrr(hits_for_gold, golds)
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
        "k": cfg.k,
        "rows": rows,
    }


def cmd_eval(args) -> int:
    cfg = load_config(args.config)
    cfg, index = _load_for_ask(args, cfg)
    questions = _load_questions(Path(args.questions))
    started = time.perf_counter()
    summary = evaluate_index(index, questions, cfg)
    summary["wall_sec"] = round(time.perf_counter() - started, 3)
    text = json.dumps(summary, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8", newline="\n")
    print(text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="autorag2", description="CPU 向けの小さな RAG")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    index = sub.add_parser("index", help="資料を取り込む")
    index.add_argument("--docs", required=True)
    index.add_argument("--config", required=True)
    index.add_argument("--out", required=True)
    index.add_argument("--backend", choices=("onnx", "hash"))
    index.add_argument("--no-dense", action="store_true")
    index.set_defaults(func=cmd_index)

    ask = sub.add_parser("ask", help="1問に答える")
    ask.add_argument("question")
    ask.add_argument("--config", required=True)
    ask.add_argument("--index", required=True)
    ask.add_argument("--backend", choices=("onnx", "hash"))
    ask.add_argument("--no-dense", action="store_true")
    ask.add_argument("--json", action="store_true")
    ask.add_argument("--verbose", action="store_true")
    ask.set_defaults(func=cmd_ask)

    ev = sub.add_parser("eval", help="質問ファイルを採点する")
    ev.add_argument("--config", required=True)
    ev.add_argument("--index", required=True)
    ev.add_argument("--questions", required=True)
    ev.add_argument("--out")
    ev.add_argument("--backend", choices=("onnx", "hash"))
    ev.add_argument("--no-dense", action="store_true")
    ev.set_defaults(func=cmd_eval)
    return parser


def main(argv=None) -> int:
    _utf8()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
