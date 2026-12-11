"""本人の文の見本 5 本(設計 5章・exp9)。文字列を返すだけ(書くのは後の段)。

本文は LLM の返事を使わず、候補の原文をそのまま抜く。
"""
from __future__ import annotations

import re

from ..analyze import load_prompt

VOICE_REQUEST = "自分で書いた文を 5 本貼ってください(連絡・報告・メモ・計画・振り返り)"
VOICE_COUNT = 5
MIN_CHARS = 200
MAX_CHARS = 600
MAX_SHOWN = 40
_BULLET = re.compile(r"^\s*(?:[-*+・●○■□▶>#]|\d+[.)．、]|[(（]\d+[)）])")


def _is_prose(par: str) -> bool:
    return not any(_BULLET.match(ln) for ln in par.splitlines() if ln.strip())


def voice_candidates(cards: list[dict], texts: dict[str, str]) -> list[dict]:
    out: list[dict] = []
    seen: set[str] = set()
    for c in cards:
        if str(c.get("by_me", "")).lower() != "yes":
            continue
        src = c.get("source")
        text = texts.get(src)
        if text is None:
            text = texts.get(c.get("tid"))
            src = c.get("tid") if text is not None else src
        if not text:
            continue
        for par in re.split(r"\n\s*\n", text):
            par = par.strip()
            if not (MIN_CHARS <= len(par) <= MAX_CHARS) or not _is_prose(par) or par in seen:
                continue
            seen.add(par)
            out.append({"src": src, "card_id": c.get("id"), "text": par})
    return out


def build_voice(llm, candidates: list[dict]) -> tuple[str, dict]:
    stats = {"calls": 0, "missing": VOICE_COUNT}
    lines = ["# 文の見本", ""]
    if not candidates:
        lines += ["(見本にできる文がありません)", ""]
        return "\n".join(lines), stats
    shown = candidates[:MAX_SHOWN]
    body = "\n\n".join(f"[index {i}]\n{c['text']}" for i, c in enumerate(shown))
    prompt = f"<documents>\n{body}\n</documents>\n\n種類の違う {VOICE_COUNT} 本を選んでください。"
    res = llm.call_json("pc_voice", load_prompt("pc_voice"), prompt, required=["picks", "features"])
    stats["calls"] = 1
    picks: list[tuple[int, str]] = []
    used: set[int] = set()
    features: list[str] = []
    if isinstance(res, dict):
        for p in res.get("picks") or []:
            try:
                idx = int(p.get("index"))
            except (TypeError, ValueError, AttributeError):
                continue
            if 0 <= idx < len(shown) and idx not in used and len(picks) < VOICE_COUNT:
                used.add(idx)
                picks.append((idx, str(p.get("type") or "その他")))
        features = [str(f).replace("\n", " ").strip() for f in (res.get("features") or []) if str(f).strip()]
    for idx in range(len(shown)):  # 選びが足りないとき、残りの候補で埋める
        if len(picks) >= min(VOICE_COUNT, len(shown)):
            break
        if idx not in used:
            used.add(idx)
            picks.append((idx, "その他"))
    for n, (idx, typ) in enumerate(picks, 1):
        c = shown[idx]
        lines += [f"## 見本 {n}({typ})[{c['card_id']}]", "", c["text"], ""]
    lines += ["## 文体の特徴", ""]
    lines += [f"- {f}" for f in features[:VOICE_COUNT]]
    stats["missing"] = VOICE_COUNT - len(picks)
    return "\n".join(lines).rstrip() + "\n", stats
