"""拒否ゲート（コードで止める。LLM は使わない）。

前ゲート（LLM に渡す前）:
  G1 質問に strict なコードがあるのに、資料に1件も無い → 断る
  G2 質問のコードは資料に名前だけ出ていて、その本文のチャンクが無い → 断る（台帳で答えられる質問は通す）
  G3 コード完全一致が 0 件で、ベクトルの最高コサイン類似度がしきい値未満 → 断る
後ゲート（LLM の返答のあと）:
  G4 返答の JSON が壊れている / 出典が無いのに答えている → 断りに差し替え
  G5 出典（文書名・ページ・chunk_id）が、渡したチャンクに無い → 断りに差し替え

しきい値 domain.cos_threshold は dev の質問だけを見て決める（held-out を見ない）。
"""
from __future__ import annotations

import json
import re

from .domain import Domain


def ledger_answerable(domain: Domain, q: str | None) -> bool:
    if not domain.ledger_question_regex:
        return False
    qn = domain.norm(q or "")
    if not re.search(domain.ledger_question_regex, qn):
        return False
    return not (domain.body_question_regex and re.search(domain.body_question_regex, qn))


def pre_gate(db, domain: Domain, info: dict, q: str | None = None):
    reasons = []
    for code, kind in info.get("code_kinds", []):
        if kind not in domain.strict_kinds:
            continue
        n = db.execute("SELECT COUNT(*) FROM chunk_codes WHERE code=?", (code,)).fetchone()[0]
        if n == 0:
            reasons.append(f"G1: {code} は資料に出てこない")
        elif kind in domain.name_only_kinds:
            has_body = db.execute("SELECT COUNT(*) FROM chunks WHERE primary_code=?", (code,)).fetchone()[0]
            if not has_body and not ledger_answerable(domain, q):
                reasons.append(f"G2: {code} は名前だけで、本文が資料にない")
    if not reasons and info.get("n_exact", 0) == 0 and (info.get("top_cos") or 0) < domain.cos_threshold:
        reasons.append(f"G3: 完全一致0件・最高コサイン {info.get('top_cos')} < {domain.cos_threshold}")
    return (len(reasons) > 0), reasons


def parse_llm_json(text: str | None):
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def _doc_match(name, chunk) -> bool:
    n = re.sub(r"\s", "", name or "")
    dn = re.sub(r"\s", "", chunk["doc_name"])
    return bool(n) and (n in dn or dn in n or n in chunk["file_name"])


def refusal(domain: Domain) -> dict:
    return {"answer": domain.refusal_text, "citations": [], "refused": True}


def post_gate(domain: Domain, out, passed: list):
    """out: LLM の JSON（dict か None）。passed: LLM に渡したチャンク。返り値: (出力, 理由のリスト)"""
    if not isinstance(out, dict) or not {"answer", "citations", "refused"} <= set(out):
        return refusal(domain), ["G4: 返答のJSONが壊れている"]
    if out["refused"]:
        return refusal(domain), []
    if not out["citations"]:
        return refusal(domain), ["G4: 出典なしで答えている"]
    ids = {ch["chunk_id"] for ch in passed}
    bad = []
    for c in out["citations"]:
        try:
            page = int(str(c.get("page")).lstrip("p."))
        except (TypeError, ValueError):
            bad.append(c)
            continue
        cid = c.get("chunk_id")
        if cid and cid not in ids:
            bad.append(c)
            continue
        if not any(_doc_match(c.get("doc"), ch) and ch["page_start"] <= page <= ch["page_end"] for ch in passed):
            bad.append(c)
    if bad:
        return refusal(domain), [f"G5: 渡していない出典 {bad}"]
    return out, []
