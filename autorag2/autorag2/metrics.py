"""Lexical metrics. No LLM judge."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"\s+", "", text)


def keywords_ok(answer: str, keywords: list) -> bool:
    compact = _norm(answer)

    def one(keyword: str) -> bool:
        return any(alt in (answer or "") or _norm(alt) in compact for alt in str(keyword).split("|") if alt)

    return all(one(keyword) for keyword in (keywords or []))


def char_f1(answer: str, reference: str) -> float:
    pred = list(_norm(answer))
    gold = list(_norm(reference))
    if not pred or not gold:
        return 0.0
    overlap = sum((Counter(pred) & Counter(gold)).values())
    if not overlap:
        return 0.0
    precision = overlap / len(pred)
    recall = overlap / len(gold)
    return 2 * precision * recall / (precision + recall)


def _covers(hit: dict, gold: dict) -> bool:
    source = (hit.get("source") or "").lower()
    if str(gold.get("file") or "").lower() not in source:
        return False
    blob = f"{hit.get('heading') or ''}\n{hit.get('text') or hit.get('body') or ''}".lower()
    heading = str(gold.get("heading") or "").lower()
    return bool(heading) and heading in blob


def recall_all(hits: list[dict], golds: list[dict], k: int) -> float | None:
    if not golds:
        return None
    top = hits[:k]
    return 1.0 if all(any(_covers(hit, gold) for hit in top) for gold in golds) else 0.0


def recall_any(hits: list[dict], golds: list[dict], k: int) -> float | None:
    if not golds:
        return None
    top = hits[:k]
    return 1.0 if any(_covers(hit, gold) for hit in top for gold in golds) else 0.0


def mrr(hits: list[dict], golds: list[dict]) -> float | None:
    if not golds:
        return None
    for rank, hit in enumerate(hits, start=1):
        if any(_covers(hit, gold) for gold in golds):
            return 1.0 / rank
    return 0.0


def percentile(values: list[float], pct: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    pos = int(round((pct / 100.0) * (len(ordered) - 1)))
    return ordered[max(0, min(len(ordered) - 1, pos))]
