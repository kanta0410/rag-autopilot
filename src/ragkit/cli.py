"""コマンド: python -m ragkit {ingest|inspect|ask|search}"""
from __future__ import annotations

import argparse
import json
import sys

from .domain import load_domain
from .inspect_chunks import render_report
from .llm import get_llm
from .rag import MODES, Engine
from .store import DEFAULT_DB, connect, ingest


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ragkit")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--domain", default=None, help="ドメイン設定（YAML/JSON）。既定は domain/domain.yaml → domain/example.yaml")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("ingest", help="資料（PDF・Markdown・テキスト）のフォルダを取り込む（DB は作り直す）")
    p.add_argument("--docs-dir", "--pdf-dir", dest="docs_dir", required=True, help="--pdf-dir は別名")
    p.add_argument("--chunks-out", default="data/chunks.jsonl")

    p = sub.add_parser("inspect", help="チャンクを確かめる（警告とサンプル）")
    p.add_argument("--sample", type=int, default=8)

    p = sub.add_parser("search", help="検索だけ（LLM なし）")
    p.add_argument("question")
    p.add_argument("-k", type=int, default=5)

    p = sub.add_parser("ask", help="質問に答える")
    p.add_argument("question")
    p.add_argument("--mode", choices=MODES, default="adaptive")
    p.add_argument("--llm", choices=("claude-cli", "extractive", "none"), default="claude-cli")
    p.add_argument("--model", default="haiku")
    p.add_argument("--full", action="store_true", help="検索の経過も出す")

    a = ap.parse_args(argv)
    dom = load_domain(a.domain)
    if a.cmd == "ingest":
        res = ingest(a.docs_dir, dom, a.db, chunks_out=a.chunks_out)
        print(json.dumps(res, ensure_ascii=False))
        return 0
    db = connect(a.db)
    if a.cmd == "inspect":
        print(render_report(db, dom, a.sample))
        return 0
    if a.cmd == "search":
        from .search import hybrid
        hits, info = hybrid(db, dom, a.question, a.k)
        print(json.dumps(info, ensure_ascii=False))
        for i, h in enumerate(hits, 1):
            print(f"{i}. [{h['doc_type']}] {h['doc_name']} p.{h['page_start']} {h['heading']}  rrf={h['rrf']} ranks={h['ranks']}")
            print("   " + h["body"][:120].replace("\n", " "))
        return 0
    if a.llm == "none":   # LLM を呼ばない: 検索と前ゲートの結果だけ見る
        from .gate import pre_gate
        from .search import hybrid
        hits, info = hybrid(db, dom, a.question, 5)
        stop, reasons = pre_gate(db, dom, info, a.question)
        out = {"pre_gate_stop": stop, "pre_gate": reasons, "query_info": info,
               "hits": [{k: h[k] for k in ("chunk_id", "doc_name", "page_start", "heading", "rrf", "ranks", "cos")} for h in hits]}
        json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
        print()
        return 0
    llm = get_llm(a.llm, a.model)
    r = Engine(db, dom, llm).answer(a.question, a.mode)
    if not a.full:
        r = {k: r.get(k) for k in ("answer", "citations", "refused", "agent_used", "tool_calls", "pre_gate", "post_gate", "error")}
    json.dump(r, sys.stdout, ensure_ascii=False, indent=1)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
