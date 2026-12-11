"""芯 5 ファイル・索引・聞くことの文字列を作る(設計 5章)。書くのは後の段(このモジュールは書かない)。

芯は 1 文ごとに出典 `[c-0123]` を付けさせ、機械で検査する。
"""
from __future__ import annotations

import re
from datetime import date, timedelta

from ..analyze import load_prompt

CORE_FILES = ("who-i-am", "work", "interests", "rules", "now")
CORE_MAX_CHARS = 12000
MIN_CITED = 0.9
NOW_DAYS = 90
TOPIC_MIN, TOPIC_MAX = 8, 15
QUESTION_COUNT = 10
_PER_FILE_MAX = CORE_MAX_CHARS // len(CORE_FILES)
_CITE = re.compile(r"\[(c-\d+)\]")
_SENT = re.compile(r"[^。]*?。(?:\s*\[c-\d+\])*|[^。]+$")
_BULLET = re.compile(r"^(\s*(?:[-*+・]|\d+[.)．])\s+)")
_ROLE = {
    "who-i-am": "人となり", "work": "仕事(役割・相手・進め方)", "interests": "関心",
    "rules": "決まり・好み(どう決めるか・やらないこと)", "now": "今(日付つき)",
}


def _list(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        return [v] if v.strip() else []
    return [str(x) for x in v if str(x).strip()]


def core_materials(cards: list[dict]) -> list[dict]:
    first = [c for c in cards if _list(c.get("about_me")) and _list(c.get("about_me")) != ["なし"]]
    ids = {id(c) for c in first}
    second = [c for c in cards if id(c) not in ids and c.get("kind") in ("preference", "decision", "experience")]
    return first + second


def check_citations(md: str, card_ids: set[str]) -> tuple[str, float]:
    total = cited = 0
    out: list[str] = []
    for line in md.split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            out.append(line)
            continue
        m = _BULLET.match(line)
        prefix = m.group(1) if m else ""
        kept: list[str] = []
        for s in _SENT.findall(line[len(prefix):]):
            if not s.strip():
                continue
            total += 1
            tags = _CITE.findall(s)
            if tags:
                cited += 1
            if any(t in card_ids for t in tags):
                kept.append(_CITE.sub(lambda mm: mm.group(0) if mm.group(1) in card_ids else "", s))
        if kept:
            out.append(prefix + "".join(kept))
    ratio = cited / total if total else 1.0
    return "\n".join(out), ratio


def _card_line(c: dict) -> str:
    about = " / ".join(_list(c.get("about_me")))[:200]
    points = " / ".join(_list(c.get("points"))[:3])[:200]
    return (f"[{c.get('id')}] {c.get('title', '')} ({c.get('source_mtime', '')}, {c.get('kind', '')})"
            f" 本人: {about} 要点: {points}")


def _prompt(name: str, mats: list[dict], today: str) -> str:
    body = "\n".join(_card_line(c) for c in mats)[:40000]
    return (f"ファイル: {name}\n役割: {_ROLE[name]}\n今日: {today}\n\n<documents>\n{body}\n</documents>\n\n"
            "このファイルの本文を書いてください。")


def _recent(cards: list[dict], today: str) -> list[dict]:
    try:
        limit = date.fromisoformat(today[:10]) - timedelta(days=NOW_DAYS)
    except ValueError:
        return list(cards)
    out = []
    for c in cards:
        try:
            if date.fromisoformat(str(c.get("source_mtime", ""))[:10]) >= limit:
                out.append(c)
        except ValueError:
            continue
    return out


def _shrink(files: dict[str, str]) -> dict[str, str]:
    """合計が上限を超えたら、長い物から末尾の行を落とす(見出しは残す)。"""
    files = dict(files)
    while sum(len(v) for v in files.values()) > CORE_MAX_CHARS:
        name = max(files, key=lambda k: len(files[k]))
        lines = files[name].split("\n")
        idx = next((i for i in range(len(lines) - 1, -1, -1)
                    if lines[i].strip() and not lines[i].lstrip().startswith("#")), None)
        if idx is None:
            files[name] = files[name][:max(0, len(files[name]) - 200)]
        else:
            del lines[idx]
            files[name] = "\n".join(lines)
    return files


def build_core(llm, cards: list[dict], today: str) -> tuple[dict[str, str], dict]:
    system = load_prompt("pc_core")
    ids = {c["id"] for c in cards if c.get("id")}
    stats = {"calls": 0, "dropped_sentences": 0, "cited_ratio": {}, "unknowns": []}
    files: dict[str, str] = {}
    all_mats = core_materials(cards)
    for name in CORE_FILES:
        mats = _recent(cards, today) if name == "now" else all_mats
        if name == "now" and not mats:
            files[name] = f"# 今\n\n最近 {NOW_DAYS} 日の文書がありません({today} 時点)。\n"
            stats["cited_ratio"][name] = 1.0
            continue
        md, ratio = "", 0.0
        for attempt in range(2):
            res = llm.call_json("pc_core", system, _prompt(name, mats, today), required=["markdown", "unknowns"])
            stats["calls"] += 1
            if not isinstance(res, dict):
                md, ratio = "", 0.0
                continue
            raw = str(res.get("markdown", ""))
            md, ratio = check_citations(raw, ids)
            stats["dropped_sentences"] += _count(raw) - _count(md)
            stats["unknowns"] += [str(u) for u in _list(res.get("unknowns"))]
            if ratio >= MIN_CITED:
                break
        if name == "now" and md and today not in md:
            md = md.rstrip("\n") + f"\n\n(更新: {today})\n"
        files[name] = md.strip("\n") + "\n" if md.strip() else f"# {name}\n"
        stats["cited_ratio"][name] = ratio
    return _shrink(files), stats


def _count(md: str) -> int:
    n = 0
    for line in md.split("\n"):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = _BULLET.match(line)
        n += sum(1 for s in _SENT.findall(line[len(m.group(1)) if m else 0:]) if s.strip())
    return n


def build_index(llm, cards: list[dict]) -> tuple[str, dict]:
    by_id = {c["id"]: c for c in cards if c.get("id")}
    body = "\n".join(f"[{c['id']}] {c.get('title', '')} ({', '.join(_list(c.get('topic')))})" for c in cards)[:40000]
    prompt = f"<documents>\n{body}\n</documents>\n\n話題を {TOPIC_MIN}〜{TOPIC_MAX} 個に分けてください。"
    res = llm.call_json("pc_index", load_prompt("pc_index"), prompt, required=["topics"])
    stats = {"calls": 1, "topics": 0}
    lines = ["# 索引", ""]
    topics = res.get("topics") if isinstance(res, dict) else None
    for t in (topics or [])[:TOPIC_MAX]:
        if not isinstance(t, dict):
            continue
        seen: list[str] = []
        for cid in _list(t.get("card_ids")):
            if cid in by_id and cid not in seen:
                seen.append(cid)
        if not seen:
            continue
        stats["topics"] += 1
        lines += [f"## {str(t.get('name', '')).strip()}({len(seen)} 件)", ""]
        lines += [f"- [{cid}] {by_id[cid].get('title', '')}" for cid in seen]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n", stats


def build_open_questions(llm, cards: list[dict], unknowns: list[str], extra: list[str] = ()) -> tuple[str, dict]:
    titles = "\n".join(f"- {c.get('title', '')}" for c in cards)[:20000]
    unk = "\n".join(f"- {u}" for u in unknowns)[:8000]
    prompt = (f"<documents>\n分からないこと:\n{unk}\n\nカードの題:\n{titles}\n</documents>\n\n"
              f"本人に聞く問いを {QUESTION_COUNT} 問作ってください。")
    res = llm.call_json("pc_questions", load_prompt("pc_questions"), prompt, required=["questions"])
    qs = [str(q).replace("\n", " ").strip() for q in (res.get("questions") if isinstance(res, dict) else None) or []
          if str(q).strip()]
    ex = [str(e).replace("\n", " ").strip() for e in extra if str(e).strip()]
    allq = (ex + qs)[:QUESTION_COUNT]
    lines = ["# 聞くこと", ""] + [f"{i}. {q}" for i, q in enumerate(allq, 1)]
    return "\n".join(lines) + "\n", {"calls": 1, "questions": len(allq)}
