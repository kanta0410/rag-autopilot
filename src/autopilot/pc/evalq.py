"""KB の評価(設計 4章 P9): 問いを作る → 答えさせる → 採点 → 報告。

- 問い: fact(カードで答えが決まる)と refuse(KB に無い)。refuse は 2 割。本人の問い(user)は採点しない。
- 当たり: fact = 出典に card_id がある かつ 中身が正しい(採点役)/ refuse = 断った。合格は当たり率 80% 以上。
- 書くのは sink 経由だけ。
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from autopilot.analyze import load_prompt

PASS_RATE = 0.8
REFUSE_SHARE = 0.2


def _card_line(c: dict) -> str:
    pts = [str(p) for p in (c.get("points") or [])][:5]
    return json.dumps({"card_id": c.get("id"), "title": c.get("title"), "points": pts}, ensure_ascii=False)


def make_questions(llm, cards: list[dict], n: int, seed: int = 0) -> list[dict]:
    """カードを選び(seed で決まる)、1 回の呼び出しで n 問を作る。実在しない card_id の fact は捨てる。"""
    n_ref = round(n * REFUSE_SHARE)
    n_fact = max(0, n - n_ref)
    rng = random.Random(seed)
    pool = sorted(cards, key=lambda c: str(c.get("id")))
    picked = rng.sample(pool, min(len(pool), n_fact))
    prompt = (f"作る問い: fact: {n_fact} 問・refuse: {n_ref} 問\n<cards>\n"
              + "\n".join(_card_line(c) for c in picked) + "\n</cards>")
    reply = llm.call_json("pc_eval", load_prompt("pc_eval_q"), prompt, required=["questions"])
    if not isinstance(reply, dict) or not isinstance(reply.get("questions"), list):
        return []
    valid = {str(c.get("id")) for c in picked}
    facts, refuses = [], []
    for raw in reply["questions"]:
        if not isinstance(raw, dict) or not str(raw.get("q") or "").strip():
            continue
        q = str(raw["q"]).strip()
        if raw.get("kind") == "fact":
            if str(raw.get("card_id")) in valid and len(facts) < n_fact:
                facts.append({"q": q, "card_id": str(raw["card_id"]), "kind": "fact",
                              "expected": str(raw.get("expected") or "")})
        elif raw.get("kind") == "refuse" and len(refuses) < n_ref:
            refuses.append({"q": q, "card_id": "", "kind": "refuse", "expected": ""})
    return facts + refuses


def add_user_questions(questions: list[dict], user_qs: list[str]) -> list[dict]:
    extra = [{"q": str(q).strip(), "card_id": "", "kind": "user", "expected": ""} for q in user_qs if str(q).strip()]
    return list(questions) + extra


def _rate(num: int, den: int):
    return None if den == 0 else num / den


def run_eval(questions: list[dict], answer_fn, judge_llm) -> dict:
    system = load_prompt("pc_eval_judge")
    rows = []
    hits = n = cite_n = cite_ok = ref_n = ref_ok = 0
    for it in questions:
        kind = it.get("kind")
        ans = answer_fn(it["q"]) or {}
        row = {"q": it["q"], "kind": kind, "card_id": it.get("card_id", ""), "answer": ans.get("answer"),
               "refused": bool(ans.get("refused")), "cited": None, "correct": None, "hit": None}
        if kind == "fact":
            n += 1
            cite_n += 1
            row["cited"] = any(c.get("id") == it.get("card_id") for c in ans.get("cards") or [])
            cite_ok += row["cited"]
            prompt = (f"<question>{it['q']}</question>\n<expected>{it.get('expected', '')}</expected>\n"
                      f"<answer>{ans.get('answer') or ''}</answer>")
            j = judge_llm.call_json("pc_eval", system, prompt, required=["ok"])
            row["correct"] = bool(isinstance(j, dict) and j.get("ok") is True)
            row["hit"] = row["cited"] and row["correct"]
        elif kind == "refuse":
            n += 1
            ref_n += 1
            row["hit"] = row["refused"]
            ref_ok += row["hit"]
        hits += bool(row["hit"])
        rows.append(row)
    hit_rate = hits / n if n else 0.0
    return {"n": n, "hit_rate": hit_rate, "cite_rate": _rate(cite_ok, cite_n), "refuse_rate": _rate(ref_ok, ref_n),
            "pass": hit_rate >= PASS_RATE, "rows": rows}


def _pct(x) -> str:
    return "-" if x is None else f"{x:.0%}"


def write_report(sink, kb_root, questions: list[dict], result: dict) -> Path:
    kb = Path(kb_root)
    sink.write_text(kb / "eval" / "questions.jsonl",
                    "".join(json.dumps(q, ensure_ascii=False) + "\n" for q in questions))
    lines = [
        "# KB の評価", "",
        f"- 当たり率: {_pct(result.get('hit_rate'))}(採点した {result.get('n', 0)} 問・合格は {PASS_RATE:.0%} 以上)",
        f"- 出典の率: {_pct(result.get('cite_rate'))}",
        f"- 断った率: {_pct(result.get('refuse_rate'))}",
        f"- 合格: {'合格' if result.get('pass') else '不合格'}", "",
        "## 本人の ○×(自分の目で見て付ける)", "",
        "| 問い | ○× | メモ |", "|---|---|---|",
    ]
    for r in result.get("rows", []):
        if r.get("kind") == "user":
            lines.append(f"| {str(r['q']).replace('|', '/')} |  |  |")
    lines += ["|  |  |  |", ""]
    return sink.write_text(kb / "eval" / "REPORT.md", "\n".join(lines))
