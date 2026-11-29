"""採点（LLM ジャッジなし。ルールだけ）。

質問ファイル（JSONL・1行1問）の形式:
  {"id": "Q01", "q": "質問", "keywords": ["正解の要点1", "要点2"],   # 答えに全部入っていれば正解
   "gold": [{"file": "01_pump", "page": 2, "heading": "F-101"}],     # 根拠: 文書名の一部・ページ・見出しの一部（chunk_id でも可）
   "tier": 1,                                                        # 段階 1=単純 2=複合 3=文書またぎ（自由に決めてよい）
   "expect_refuse": false,                                           # true = 資料に無いので断るのが正解
   "split": "dev"}                                                   # dev か heldout（heldout は直すとき見ない）

gold は再取り込みで chunk_id が変わっても壊れないよう、(文書名・ページ・見出し) で DB から chunk_id に直して使う。
"""
from __future__ import annotations

import re

MISSING = -1   # 正解チャンクに届かなかった


def _n(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def keywords_ok(answer: str, keywords: list) -> bool:
    a = answer or ""
    # 要点の中の「|」は「または」（同じ意味の書き方の違い。例: "2026-04-20|4月20日"）
    def one(kw):
        return any((alt in a) or (_n(alt) in _n(a)) for alt in kw.split("|") if alt)
    return all(one(kw) for kw in (keywords or []))


def resolve_gold(db, gold: list) -> list:
    """gold の各項目 → その項目に当たる chunk_id の集合（list of set）。"""
    out = []
    for g in gold or []:
        if isinstance(g, str):
            out.append({g})
            continue
        if g.get("chunk_id"):
            out.append({g["chunk_id"]})
            continue
        sql, args = "SELECT chunk_id FROM chunks WHERE 1=1", []
        if g.get("file"):
            sql += " AND file_name LIKE ?"
            args.append(f"%{g['file']}%")
        if g.get("page") is not None:
            sql += " AND page_start <= ? AND page_end >= ?"
            args += [int(g["page"]), int(g["page"])]
        if g.get("heading"):
            sql += " AND heading LIKE ?"
            args.append(f"%{g['heading']}%")
        out.append({r[0] for r in db.execute(sql, args)})
    return out


def citation_ok(citations: list, gold_sets: list) -> bool:
    if not gold_sets:
        return True
    cited = {c.get("chunk_id") for c in (citations or []) if c.get("chunk_id")}
    return all(bool(gs & cited) for gs in gold_sets)


def first_hit_step(first_hit_at: dict, gold_sets: list):
    """None=gold なし / MISSING=届かず / 0=最初の検索で全部 / n=n手目で全部そろった。"""
    if not gold_sets:
        return None
    steps = []
    for gs in gold_sets:
        s = [first_hit_at[c] for c in gs if c in first_hit_at]
        if not s:
            return MISSING
        steps.append(min(s))
    return max(steps)


def bucket(step, agent_used: bool) -> str:
    if step is None:
        return "gold なし"
    if step == MISSING:
        return "届かず"
    if step == 0:
        return "手0（最初の検索）" if agent_used else "一発（エージェント不要）"
    return f"手{step}"


def score_row(result: dict, spec: dict, gold_sets: list) -> dict:
    answer = result.get("answer") or ""
    refused = bool(result.get("refused"))
    expect_refuse = bool(spec.get("expect_refuse"))
    ev = set(result.get("evidence_chunk_ids") or [])
    recall = (sum(1 for gs in gold_sets if gs & ev) / len(gold_sets)) if gold_sets else 1.0
    kw = True if expect_refuse else keywords_ok(answer, spec.get("keywords") or [])
    cite = True if expect_refuse else citation_ok(result.get("citations"), gold_sets)
    ref_ok = refused == expect_refuse
    if result.get("error") or result.get("answer") is None and not refused:
        correct, reason = False, "error"
    elif expect_refuse:
        correct, reason = ref_ok, (None if ref_ok else "答えてはいけない質問に答えた")
    elif refused:
        correct, reason = False, "断りすぎ"
    elif not kw:
        correct, reason = False, "正解の要点が答えに無い"
    elif not cite:
        correct, reason = False, "根拠チャンクを引用していない"
    else:
        correct, reason = True, None
    return {"correct": correct, "refuse_ok": ref_ok, "keywords_ok": kw, "citation_ok": cite, "fail_reason": reason,
            "evidence_recall": recall, "first_hit_step": first_hit_step(result.get("first_hit_at") or {}, gold_sets)}
