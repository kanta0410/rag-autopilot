"""エージェントの道具4つ。どれも検索・ルールの薄い包み（LLM は使わない）。

  search            ハイブリッド検索（言い換えた質問で）
  lookup_code       コード完全一致
  get_chunk         chunk_id で本文を取る
  check_applicability  通知の適用判定（domain の applicability があるとき）
"""
from __future__ import annotations

from . import rules
from .domain import Domain
from .safe_text import clamp_int
from .search import chunk_to_hit, get_chunk as _get_chunk, hybrid, search_exact

TOOL_NAMES = ("search", "lookup_code", "get_chunk", "check_applicability")


def summarize(h: dict) -> dict:
    body = h.get("body") or ""
    return {"chunk_id": h["chunk_id"], "doc_name": h["doc_name"], "page_start": h["page_start"], "page_end": h["page_end"],
            "doc_type": h.get("doc_type"), "heading": h.get("heading"), "section_path": h.get("section_path"),
            "body_head": body[:300], "body": body, "cos": h.get("cos"), "rrf": h.get("rrf")}


class Toolbox:
    def __init__(self, db, domain: Domain, embedder=None):
        self.db, self.domain, self.embedder = db, domain, embedder

    def search(self, query: str, k: int = 5) -> dict:
        query = "" if query is None else str(query)[:500]
        hits, info = hybrid(self.db, self.domain, query, clamp_int(k, 5, 1, 20), self.embedder)
        return {"query": query, "hits": [summarize(h) for h in hits], "info": info}

    def lookup_code(self, code: str) -> dict:
        code = "" if not isinstance(code, str) else code[:200]
        ids = search_exact(self.db, [self.domain.norm(code)])
        out = []
        for cid in ids[:20]:
            row = self.db.execute("SELECT * FROM chunks WHERE id=?", (cid,)).fetchone()
            if row:
                out.append(summarize(chunk_to_hit(row)))
        return {"code": code, "hits": out, "n": len(out)}

    def get_chunk(self, chunk_id: str) -> dict:
        if not isinstance(chunk_id, str) or not chunk_id or len(chunk_id) > 200 or "\x00" in chunk_id:
            return {"error": "chunk_id が不正", "hits": []}
        h = _get_chunk(self.db, chunk_id)
        if h is None:
            return {"error": f"chunk_id {chunk_id} が無い", "hits": []}
        return summarize(h)

    def check_applicability(self, **facts) -> dict:
        if not self.domain.applicability:
            return {"error": "このドメインには applicability の設定が無い", "checks": []}
        notices = rules.load_notices(self.db, self.domain)
        f = {"source": {k: "引数" for k, v in facts.items() if v}, **{k: v for k, v in facts.items() if v}}
        checks = []
        for nid, cond in notices.items():
            verdict, why = rules.judge(self.domain, cond, f)
            checks.append({"notice": nid, "verdict": verdict, "why": why, "page": cond["page"], "doc": cond["doc"]})
        return {"facts": facts, "checks": checks}

    def run(self, tool: str, args: dict) -> dict:
        if not isinstance(args, dict):
            return {"error": "args はオブジェクト"}
        if tool == "search":
            return self.search(args.get("query", ""), args.get("k"))
        if tool == "lookup_code":
            return self.lookup_code(args.get("code", ""))
        if tool == "get_chunk":
            return self.get_chunk(args.get("chunk_id", ""))
        if tool == "check_applicability":
            facts = {}
            for k, v in args.items():
                if isinstance(k, str) and len(k) <= 40 and isinstance(v, (str, int, float)) and not isinstance(v, bool):
                    facts[k] = v[:500] if isinstance(v, str) else v
            return self.check_applicability(**facts)
        return {"error": f"unknown tool {tool}"}


def codes_missing_in_evidence(domain: Domain, question: str, evidence: list) -> list:
    """質問の strict なコードのうち、証拠本文に無いもの。"""
    text = domain.norm(" ".join((e.get("body") or e.get("body_head") or "") for e in evidence))
    return [c for c, k in domain.extract_codes(question) if k in domain.strict_kinds and c not in text]
