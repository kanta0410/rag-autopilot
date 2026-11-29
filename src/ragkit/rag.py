"""入口: 質問 → 検索 → 前ゲート → 通常 RAG（下書き）→ 足りたか判定 → 足りれば後ゲート／足りなければエージェント → 最終生成 → 後ゲート。

mode:
  adaptive  通常 RAG を1周し、足りないときだけエージェント（既定）
  normal    通常 RAG だけ（比較用）
  agent     必ずエージェント（比較用）
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from .agent import final_generate, run_agent
from .domain import Domain, load_domain
from .gate import parse_llm_json, post_gate, pre_gate, refusal
from .prompts import build_user, system_prompt
from .rules import applicability_notes, notes_shown
from .search import get_chunk, hybrid
from .store import connect
from .sufficiency import check_sufficiency
from .tools import Toolbox

MODES = ("adaptive", "normal", "agent")


@dataclass
class Engine:
    db: object
    domain: Domain
    llm: object = None          # llm(system, prompt) -> dict。None なら LLM を呼ばない
    embedder: object = None
    tools: Toolbox = field(init=False)

    def __post_init__(self):
        self.tools = Toolbox(self.db, self.domain, self.embedder)

    @classmethod
    def open(cls, db_path=None, domain_path=None, llm=None, embedder=None):
        return cls(connect(db_path), load_domain(domain_path), llm, embedder)

    # ---- 下書き（通常 RAG の生成）
    def _draft(self, question: str, hits: list) -> dict:
        if self.llm is None:
            return {"draft": True, "answer": None, "citations": [], "refused": None}
        full = [h2 for h in hits if (h2 := get_chunk(self.db, h["chunk_id"]))]
        alias_vals = None
        notes, facts = applicability_notes(self.db, self.domain, question, alias_vals)
        shown = notes_shown(self.domain, question, notes, facts)
        r = self.llm(system_prompt(self.domain), build_user(question, full, shown))
        if not r.get("ok"):
            return {"draft": True, "error": r.get("error"), "answer": None, "citations": [], "refused": None}
        parsed = parse_llm_json(r["text"]) or {}
        return {"draft": True, "answer": parsed.get("answer"), "citations": parsed.get("citations") or [],
                "refused": parsed.get("refused"), "_full": full}

    def answer(self, question: str, mode: str = "adaptive") -> dict:
        if mode not in MODES:
            raise ValueError(f"mode は {MODES} のどれか")
        t0 = time.time()
        dom = self.domain
        trace = []
        hits, info = hybrid(self.db, dom, question, 5, self.embedder)
        trace.append({"phase": "search", "tool": "search", "chunk_ids": [h["chunk_id"] for h in hits], "info": info})
        base = {"question": question, "mode": mode, "trace": trace}

        stop, reasons = pre_gate(self.db, dom, info, question)
        if stop:
            return {**base, **refusal(dom), "agent_used": False, "tool_calls": 0, "pre_gate": reasons,
                    "first_hit_at": {}, "evidence_chunk_ids": [], "sec": round(time.time() - t0, 3)}

        seeds = [{k: h[k] for k in ("chunk_id", "doc_name", "page_start", "page_end", "doc_type", "heading",
                                    "section_path", "cos", "rrf")} | {"body_head": h["body"][:300], "body": h["body"]} for h in hits]

        def finish(out: dict, evidence_ids, first_hit_at, agent_used, tool_calls, **extra):
            out = {k: v for k, v in out.items() if k != "_full"}
            return {**base, **out, "agent_used": agent_used, "tool_calls": tool_calls, "first_hit_at": first_hit_at,
                    "evidence_chunk_ids": list(evidence_ids), "sec": round(time.time() - t0, 3), **extra}

        seed_hit_at = {h["chunk_id"]: 0 for h in hits}
        if mode == "agent":
            ag = run_agent(dom, self.tools, question, seeds, "", self.llm)
            trace.extend(ag["trace"])
            out = final_generate(dom, self.db, question, ag["evidence"], self.llm, ag["extra_notes"])
            return finish(out, [e["chunk_id"] for e in ag["evidence"]], ag["first_hit_at"], True, 1 + ag["tool_calls"])

        draft = self._draft(question, hits)
        trace.append({"phase": "draft", "answer": draft.get("answer"), "refused": draft.get("refused")})
        full = draft.get("_full") or [h2 for h in hits if (h2 := get_chunk(self.db, h["chunk_id"]))]

        if mode == "normal":
            parsed = {k: draft.get(k) for k in ("answer", "citations", "refused")} if draft.get("answer") is not None else None
            out, post = post_gate(dom, parsed, full)
            return finish({**out, "post_gate": post}, [h["chunk_id"] for h in hits], seed_hit_at, False, 1)

        suff = check_sufficiency(dom, question, seeds, draft, info, self.llm)
        trace.append({"phase": "sufficiency", **suff})
        if suff.get("sufficient") and draft.get("answer") is not None:
            parsed = {k: draft.get(k) for k in ("answer", "citations", "refused")}
            out, post = post_gate(dom, parsed, full)
            return finish({**out, "post_gate": post}, [h["chunk_id"] for h in hits], seed_hit_at, False, 1, sufficiency=suff)

        ag = run_agent(dom, self.tools, question, seeds, suff.get("missing", ""), self.llm)
        trace.extend(ag["trace"])
        out = final_generate(dom, self.db, question, ag["evidence"], self.llm, ag["extra_notes"])
        # 下書きが後ゲートを通り、最終生成が断り・失敗だったときだけ下書きに戻す
        if (out.get("error") or out.get("refused")) and draft.get("answer") and not draft.get("refused"):
            parsed = {k: draft.get(k) for k in ("answer", "citations", "refused")}
            out2, post = post_gate(dom, parsed, full)
            if not post and not out2["refused"]:
                trace.append({"phase": "fallback", "kind": "provisional"})
                out = {**out2, "post_gate": post, "fallback": "provisional"}
        return finish(out, [e["chunk_id"] for e in ag["evidence"]], ag["first_hit_at"], True, 1 + ag["tool_calls"],
                      sufficiency_initial=suff)
