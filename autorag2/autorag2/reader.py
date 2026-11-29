"""Extractive reader. It copies sentences from passages and drops instruction-like lines."""
from __future__ import annotations

import re

from .guard import is_injection, iter_sentences
from .tokenize import CODE_RE, contains_code, find_codes, tokenize, unique

_ASK_PROC = re.compile(r"手順|やり方|どうやって")
_HAS_PROC = re.compile(r"まず|次に|ステップ|ゆるめ|対角")


def _is_question_line(sentence: str) -> bool:
    stripped = sentence.strip()
    return stripped.endswith("？") or stripped.endswith("?") or stripped.startswith(("Q:", "Q："))


def _focus_terms(question: str, idf: dict) -> list[str]:
    terms = unique(tokenize(question))
    terms.sort(key=lambda term: idf.get(term, 0.2), reverse=True)
    return terms[:8]


def _sentence_score(focus: list[str], sentence: str, heading: str, idf: dict) -> float:
    if _is_question_line(sentence):
        return 0.0
    have = set(tokenize(f"{heading}\n{sentence}"))
    total = 0.0
    for term in focus:
        if term not in have:
            continue
        weight = idf.get(term, 0.2)
        if CODE_RE.fullmatch(term):
            weight *= 0.25
        total += weight
    return total


def compose_answer(question: str, hits: list[dict], cfg, corpus_has_code, idf: dict | None = None) -> dict:
    idf = idf or {}
    codes = find_codes(question)
    missing = [code for code in codes if not corpus_has_code(code)]
    if missing:
        return {
            "answer": cfg.refusal,
            "refused": True,
            "citations": [],
            "reason": "unknown_code:" + ",".join(missing),
        }
    focus = _focus_terms(question, idf)
    usable = []
    for hit in hits:
        heading = hit.get("heading") or ""
        for sentence in iter_sentences(hit.get("text") or ""):
            if is_injection(sentence) or _is_question_line(sentence):
                continue
            usable.append((sentence, hit, _sentence_score(focus, sentence, heading, idf)))
    if _ASK_PROC.search(question or ""):
        def _procedure_ok(item) -> bool:
            sentence, hit, score = item
            if score <= 0 or not _HAS_PROC.search(sentence):
                return False
            if not codes:
                return True
            blob = f"{hit.get('heading') or ''}\n{hit.get('text') or ''}"
            return any(contains_code(blob, code) for code in codes)

        supported = [item for item in usable if _procedure_ok(item)]
        if not supported:
            return {"answer": cfg.refusal, "refused": True, "citations": [], "reason": "no_procedure"}
        usable = supported
    in_top = [item for item in usable if hits and item[1] is hits[0] and item[2] > 0]
    pool = in_top or usable
    best = max(pool, key=lambda item: (item[2], len(item[0])), default=None)
    if best is None or best[2] <= 0:
        return {"answer": cfg.refusal, "refused": True, "citations": [], "reason": "no_overlap"}
    chosen = [best[0]]
    cites = [best[1]]
    covered = set(tokenize(f"{best[1].get('heading') or ''}\n{best[0]}"))
    for term in focus:
        if term in covered or len(chosen) >= 3:
            continue
        candidates = []
        for sentence, hit, score in usable:
            if sentence in chosen or score <= 0:
                continue
            blob = set(tokenize(f"{hit.get('heading') or ''}\n{sentence}"))
            if term in blob:
                candidates.append((sentence, hit, score, blob))
        if not candidates:
            continue
        same = [item for item in candidates if item[1] is best[1]]
        sentence, hit, _score, blob = max(same or candidates, key=lambda item: (item[2], len(item[0])))
        chosen.append(sentence)
        covered |= blob
        if hit not in cites:
            cites.append(hit)
    answer = "".join(sentence if sentence.endswith(("。", "！", "？")) else sentence + "。" for sentence in chosen)
    citations = [{
        "source": hit["source"],
        "heading": hit.get("heading") or "",
        "page": hit.get("page"),
        "chunk_id": hit.get("chunk_id"),
    } for hit in cites]
    return {"answer": answer, "refused": False, "citations": citations, "reason": ""}
