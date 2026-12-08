"""カード化(設計 5章)。束ごとに LLM を 1 回呼び、kbwrite の形のカード(id なし・src 付き)を返す。

- 1 回 = 10 件まで・3 万字まで(設計 4章)。順を保って束ねる。
- 1 資料 → 1 枚。長い物は 2 枚まで。中身が無い物は skip。
- LLM の返事は信用しない: 知らない src・必須の欄が無い物は捨て、知らない値は既定に直す。
"""
from __future__ import annotations

import json

from autopilot.analyze import load_prompt

KINDS = ("fact", "experience", "preference", "decision", "plan", "reference")
BY_ME = ("yes", "no", "unknown")
CONFIDENCE = ("high", "mid", "low")
MAX_CARDS_PER_SRC = 2


def batch_items(items: list[dict], max_items: int = 10, max_chars: int = 30000) -> list[list[dict]]:
    """順を保って束ねる。1 件が max_chars を超えても、その 1 件だけの束にする。"""
    batches: list[list[dict]] = []
    cur: list[dict] = []
    chars = 0
    for it in items:
        n = len(str(it.get("text") or ""))
        if cur and (len(cur) >= max_items or chars + n > max_chars):
            batches.append(cur)
            cur, chars = [], 0
        cur.append(it)
        chars += n
    if cur:
        batches.append(cur)
    return batches


def _attr(v) -> str:
    return str(v if v is not None else "").replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")


def _safe_name(path) -> str:
    """送るのはファイル名だけ。名前の中の電話・メールなども伏せる(監査 P15)。"""
    from .redact import redact
    name = str(path or "").replace("\\", "/").rsplit("/", 1)[-1]
    return redact(name)[0]


def _build_prompt(batch: list[dict]) -> str:
    docs = []
    for it in batch:
        docs.append(
            f'<doc tid="{_attr(it.get("tid"))}" kind="{_attr(it.get("kind"))}" mtime="{_attr(it.get("mtime"))}" '
            # パスはフォルダ名(利用者名を含む)を送らない。ファイル名だけ(カードの source は手元で付ける)
            f'by_me_hint="{_attr(it.get("by_me_hint") or "unknown")}" '
            f'name="{_attr(_safe_name(it.get("path")))}">'
            f'{it.get("text") or ""}</doc>'
        )
    return "次の資料からカードを作ってください。\n\n" + "\n".join(docs)


def _str_list(v, limit: int | None = None) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, (list, tuple)):
        return []
    out = [str(x).strip() for x in v if str(x).strip()]
    return out[:limit] if limit else out


def _pick(v, allowed: tuple, default: str) -> str:
    return v if isinstance(v, str) and v in allowed else default


def _to_card(raw: dict, item: dict, today: str) -> dict | None:
    title = str(raw.get("title") or "").strip()
    points = _str_list(raw.get("points"))
    if not title or not points:
        return None
    hint = item.get("by_me_hint")
    by_me = hint if hint in ("yes", "no") else _pick(raw.get("by_me"), BY_ME, "unknown")
    return {
        "src": item["tid"],
        "title": title[:30],
        "topic": _str_list(raw.get("topic")),
        "kind": _pick(raw.get("kind"), KINDS, "fact"),
        "by_me": by_me,
        "confidence": _pick(raw.get("confidence"), CONFIDENCE, "low"),
        "points": points,
        "about_me": _str_list(raw.get("about_me"), 3),
        "quotes": [q[:80] for q in _str_list(raw.get("quotes"), 2)],
        "source": item.get("path", ""),
        "source_kind": item.get("kind", ""),
        "source_mtime": item.get("mtime", ""),
        "created": today,
    }


def make_cards(llm, items: list[dict], role: str = "pc_card", today: str = "2026-12-12") -> tuple[list[dict], dict]:
    stats = {"calls": 0, "cards": 0, "skipped": 0, "failed_batches": 0}
    system = load_prompt("pc_card")
    out: list[dict] = []
    for batch in batch_items(items):
        by_tid = {it["tid"]: it for it in batch}
        stats["calls"] += 1
        reply = llm.call_json(role, system, _build_prompt(batch), required=["cards"])
        if not isinstance(reply, dict) or not isinstance(reply.get("cards"), list):
            stats["failed_batches"] += 1
            continue
        per_src: dict[str, int] = {}
        for raw in reply["cards"]:
            if not isinstance(raw, dict):
                continue
            item = by_tid.get(raw.get("src"))
            if item is None:
                continue
            if raw.get("skip"):
                stats["skipped"] += 1
                continue
            if per_src.get(item["tid"], 0) >= MAX_CARDS_PER_SRC:
                continue
            card = _to_card(raw, item, today)
            if card is None:
                continue
            per_src[item["tid"]] = per_src.get(item["tid"], 0) + 1
            out.append(card)
    stats["cards"] = len(out)
    return out, stats
