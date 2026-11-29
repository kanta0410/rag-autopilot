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

import math
import re
import unicodedata
from difflib import SequenceMatcher

from ragkit.safe_text import like_contains

MISSING = -1   # 正解チャンクに届かなかった
PARTIAL_QUOTE_RATIO = 0.5   # 写しのこの割合以上が続けて入るチャンクを「根拠」とみなす（丸ごと入るチャンクが無いとき）


def _n(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def norm_quote(s: str) -> str:
    """写しの照合用: 全角半角をならし（NFKC）、空白を全部取る。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", s or ""))


def keywords_ok(answer: str, keywords: list) -> bool:
    a = answer or ""
    # 要点の中の「|」は「または」（同じ意味の書き方の違い。例: "2026-04-20|4月20日"）
    def one(kw):
        return any((alt in a) or (_n(alt) in _n(a)) for alt in kw.split("|") if alt)
    return all(one(kw) for kw in (keywords or []))


def _legacy_ids(db, g: dict) -> set:
    sql, args = "SELECT chunk_id FROM chunks WHERE 1=1", []
    if g.get("file"):
        sql += " AND file_name LIKE ? ESCAPE '\\'"
        args.append(like_contains(g["file"]))
    if g.get("page") is not None:
        sql += " AND page_start <= ? AND page_end >= ?"
        args += [int(g["page"]), int(g["page"])]
    if g.get("heading"):
        sql += " AND heading LIKE ? ESCAPE '\\'"
        args.append(like_contains(g["heading"]))
    return {r[0] for r in db.execute(sql, args)}


def _quote_candidates(db, g: dict) -> list:
    """(chunk_id, 正規化した本文, page_start, page_end)。file があればその文書だけ。"""
    sql, args = "SELECT chunk_id, body, page_start, page_end FROM chunks", []
    if g.get("file"):
        sql += " WHERE file_name LIKE ? ESCAPE '\\'"
        args.append(like_contains(g["file"]))
    return [(r[0], norm_quote(r[1]), r[2], r[3]) for r in db.execute(sql, args)]


def _exact_hits(cands: list, q: str, page) -> set:
    hit = [c for c in cands if q in c[1]]
    if page is not None and len(hit) > 1:
        near = [c for c in hit if c[2] is not None and c[3] is not None and c[2] <= int(page) <= c[3]]
        hit = near or hit
    return {c[0] for c in hit}


def _partial_hits(cands: list, q: str) -> set:
    need = max(1, math.ceil(len(q) * PARTIAL_QUOTE_RATIO))
    grams = {q[i:i + 3] for i in range(max(1, len(q) - 2))}
    hits = set()
    for cid, body, _, _ in cands:
        if grams and not any(gm in body for gm in grams):
            continue
        m = SequenceMatcher(None, q, body, autojunk=False).find_longest_match(0, len(q), 0, len(body))
        if m.size >= need:
            hits.add(cid)
    return hits


def resolve_gold(db, gold: list) -> list:
    """gold の各項目 → その項目に当たる chunk_id の集合（list of set）。

    quote（根拠の写し）があれば、空白と全角半角をならして部分一致で探す（丸ごと入るチャンク）。
    無ければ、写しの 50% 以上が続けて入るチャンク。quote が無い項目は rag-kit の形（file・page・heading・chunk_id）。
    """
    out = []
    for g in gold or []:
        if isinstance(g, str):
            out.append({g})
        elif g.get("chunk_id"):
            out.append({g["chunk_id"]})
        elif g.get("quote"):
            q = norm_quote(g["quote"])
            cands = _quote_candidates(db, g)
            hit = _exact_hits(cands, q, g.get("page")) if q else set()
            out.append(hit or (_partial_hits(cands, q) if q else set()))
        else:
            out.append(_legacy_ids(db, g))
    return out


def has_quote(gold: list) -> bool:
    return any(isinstance(g, dict) and g.get("quote") and not g.get("chunk_id") for g in gold or [])


def gold_integrity(db, gold: list) -> float:
    """写し（quote）が 1チャンクに丸ごと入っている割合。割れていたら下がる。quote が無ければ 1.0。"""
    items = [g for g in gold or [] if isinstance(g, dict) and g.get("quote") and not g.get("chunk_id")]
    if not items:
        return 1.0
    ok = 0
    for g in items:
        q = norm_quote(g["quote"])
        if q and _exact_hits(_quote_candidates(db, g), q, g.get("page")):
            ok += 1
    return ok / len(items)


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


# ---- 1問の点（DESIGN 5.1）
VERDICT_POINT = {"correct": 1.0, "partial": 0.5, "wrong": 0.0}


def question_point(spec: dict, result: dict, judgement: dict | None = None) -> float:
    """断る問: 断った=1・答えた=0 / 答える問: 断りに差し替え・エラー=0・judge の correct/partial/wrong=1/0.5/0。"""
    refused = bool(result.get("refused"))
    errored = bool(result.get("error")) or (result.get("answer") is None and not refused)
    if errored:
        return 0.0
    if spec.get("expect_refuse"):
        return 1.0 if refused else 0.0
    if refused:
        return 0.0
    return VERDICT_POINT.get((judgement or {}).get("verdict"), 0.0)
