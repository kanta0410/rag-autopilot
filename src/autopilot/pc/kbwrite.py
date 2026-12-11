"""KB の形を書く(設計 5章)。書くのは必ず sink のメソッドを通す(tests/pc_ast_rules.py が見張る)。

- カード: 1 枚 = 1 md。front matter(定型)→ `# 題` → 要点 → 本人について分かること → 根拠。
- 取り込みの写し: 頭の定型を外した本文を 2,000 字までで作業フォルダに書く(1 枚 = 1 チャンク)。
- manifest: カード ↔ 元のパス・ハッシュ・更新日。本文の文は入れない。
- 年表・骨組み(README・AGENTS・CLAUDE)。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .sink import safe_name

NONE_LABEL = "なし"
_FM_KEYS = ["id", "type", "title", "source", "source_kind", "source_mtime", "topic", "kind",
            "by_me", "confidence", "created"]
_LIST_KEYS = {"topic"}
_BODY_SECTIONS = {"要点": "points", "本人について分かること": "about_me", "根拠": "quotes"}


def _one_line(s) -> str:
    """改行・タブを空白にして、前後を外す(本文の 1 行に収める)。"""
    return re.sub(r"[\r\n\t]+", " ", str(s if s is not None else "")).strip()


def _as_list(v) -> list[str]:
    if v is None:
        return []
    if isinstance(v, str):
        return [v] if v else []
    return [str(x) for x in v]


def _title_part(title) -> str:
    t = safe_name(_one_line(title), max_len=40)
    if len(t) > 30:
        t = safe_name(t[:30], max_len=30)
    return t


def _date8(mtime) -> str:
    digits = re.sub(r"\D", "", str(mtime or ""))
    return digits[:8] if len(digits) >= 8 else "00000000"


def card_filename(card: dict, seq: int) -> str:
    """`<source_mtime の 8 桁>-<seq の 4 桁> <題>.md`。題は Windows で使える形・30 字まで。"""
    return f"{_date8(card.get('source_mtime'))}-{int(seq):04d} {_title_part(card.get('title'))}.md"


def _fm_value(key: str, value) -> str:
    if key in _LIST_KEYS:
        return json.dumps(_as_list(value), ensure_ascii=False)
    return json.dumps("" if value is None else str(value), ensure_ascii=False)


def _body_lines(card: dict) -> list[str]:
    lines = [f"# {_one_line(card.get('title'))}", ""]
    lines += ["## 要点"]
    points = [_one_line(p) for p in _as_list(card.get("points")) if _one_line(p)]
    lines += [f"- {p}" for p in points] or [f"- {NONE_LABEL}"]
    lines += ["", "## 本人について分かること"]
    about = [_one_line(a) for a in _as_list(card.get("about_me")) if _one_line(a)]
    lines += [f"- {a}" for a in about] or [f"- {NONE_LABEL}"]
    lines += ["", "## 根拠"]
    quotes = [_one_line(q)[:80] for q in _as_list(card.get("quotes")) if _one_line(q)]
    lines += [f"> {q}" for q in quotes] or [f"- {NONE_LABEL}"]
    return lines


def render_card(card: dict) -> str:
    fm = ["---"]
    for key in _FM_KEYS:
        if key == "type":
            fm.append('type: "card"')
            continue
        fm.append(f"{key}: {_fm_value(key, card.get(key))}")
    fm.append("---")
    return "\n".join(fm + _body_lines(card)) + "\n"


def strip_frontmatter(md: str) -> str:
    """頭の `---` から `---` までを外した本文。front matter が無ければそのまま。"""
    lines = md.splitlines(keepends=True)
    if not lines or lines[0].strip() != "---":
        return md
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            return "".join(lines[i + 1:]).lstrip("\r\n")
    return md


def _parse_fm_value(raw: str):
    raw = raw.strip()
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def parse_card(md: str) -> dict:
    """render_card の逆。"""
    card: dict = {}
    lines = md.splitlines()
    if lines and lines[0].strip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), len(lines))
        for line in lines[1:end]:
            if ":" in line:
                key, _, val = line.partition(":")
                card[key.strip()] = _parse_fm_value(val)
        body_lines = lines[end + 1:]
    else:
        body_lines = lines

    sections: dict[str, list[str]] = {}
    current = None
    body_title = None
    for line in body_lines:
        if line.startswith("## "):
            current = line[3:].strip()
            sections.setdefault(current, [])
        elif line.startswith("# ") and body_title is None and current is None:
            body_title = line[2:].strip()
        elif current is not None:
            sections[current].append(line)

    def items(name: str, prefix: str) -> list[str]:
        out = []
        for l in sections.get(name, []):
            if l.startswith(prefix):
                t = l[len(prefix):].strip()
                if t and not (prefix == "- " and t == NONE_LABEL):
                    out.append(t)
        return out

    parsed = {
        "id": card.get("id", ""),
        "title": card.get("title", body_title or ""),
        "source": card.get("source", ""),
        "source_kind": card.get("source_kind", ""),
        "source_mtime": card.get("source_mtime", ""),
        "topic": _as_list(card.get("topic")),
        "kind": card.get("kind", ""),
        "by_me": card.get("by_me", ""),
        "confidence": card.get("confidence", ""),
        "created": card.get("created", ""),
        "points": items("要点", "- "),
        "about_me": items("本人について分かること", "- "),
        "quotes": items("根拠", "> "),
    }
    return parsed


def write_card(sink, kb_root: Path, card: dict, seq: int) -> Path:
    """kb_root/cards/ に 1 枚書く。同じ名前があれば ` (2)` ` (3)` を付ける。"""
    cards_dir = Path(kb_root) / "cards"
    name = card_filename(card, seq)
    target = cards_dir / name
    n = 2
    while sink.exists(target):
        target = cards_dir / f"{name[:-3]} ({n}).md"
        n += 1
    return sink.write_text(target, render_card(card))


def write_ingest_copy(sink, work_root: Path, card: dict, seq: int, max_chars: int = 2000) -> Path:
    """取り込み用: work_root/ingest/<id>.md に、頭の定型を外した本文(`# 題` から)を max_chars まで。"""
    body = strip_frontmatter(render_card(card))
    text = body[:max_chars]
    name = safe_name(str(card.get("id") or f"c-{int(seq):04d}"), max_len=40)
    return sink.write_text(Path(work_root) / "ingest" / f"{name}.md", text)


MANIFEST_KEYS = ("id", "source", "sha256", "source_mtime", "file")


def write_manifest(sink, kb_root: Path, rows: list[dict]) -> Path:
    """_meta/manifest.jsonl。1 行 1 件。決めた欄だけを入れる(本文の文は入れない)。"""
    lines = []
    for row in rows:
        rec = {k: row.get(k) for k in MANIFEST_KEYS}
        lines.append(json.dumps(rec, ensure_ascii=False))
    text = "".join(l + "\n" for l in lines)
    return sink.write_text(Path(kb_root) / "_meta" / "manifest.jsonl", text)


def render_timeline(cards: list[dict]) -> str:
    """年月ごとの見出し・新しい順。日付は source_mtime(無ければ created)。"""
    groups: dict[str, list[tuple[str, str, str]]] = {}
    for c in cards:
        raw = str(c.get("source_mtime") or c.get("created") or "")
        digits = re.sub(r"\D", "", raw)
        ym = f"{digits[:4]}-{digits[4:6]}" if len(digits) >= 6 else "日付なし"
        day = f"{digits[:8]}" if len(digits) >= 8 else ""
        groups.setdefault(ym, []).append((day, str(c.get("id", "")), _title_part(c.get("title"))))
    out = ["# タイムライン", ""]
    # 日付なしは最後・それ以外は新しい年月から
    keys = sorted((k for k in groups if k != "日付なし"), reverse=True)
    if "日付なし" in groups:
        keys.append("日付なし")
    for ym in keys:
        out.append(f"## {ym}")
        for _day, cid, title in sorted(groups[ym], reverse=True):
            out.append(f"- [{cid}] {title}")
        out.append("")
    return "\n".join(out)


def _scope_lines(scope) -> list[str]:
    if isinstance(scope, dict):
        return [f"  - {k}: {v}" for k, v in scope.items()] or [f"  - {NONE_LABEL}"]
    labels = _as_list(scope)
    return [f"  - {x}" for x in labels] or [f"  - {NONE_LABEL}"]


def write_skeleton(sink, kb_root: Path, info: dict) -> None:
    """README.md・AGENTS.md・CLAUDE.md(中身は @AGENTS.md の 1 行)。"""
    kb = Path(kb_root)
    readme = "\n".join([
        "# 自分の知識ベース(KB)",
        "",
        "PC の文書を読んで作った、自分用の知識ベースです。",
        "",
        f"- 作った日: {info.get('created', '')}",
        "- 読んだ範囲(ラベル):",
        *_scope_lines(info.get("scope", [])),
        "",
        "## 使い方",
        "- `core\\` を先に読むと、人となり・仕事・決まりが分かります。",
        "- `cards\\` の 1 枚が 1 つの事実・出来事です。答えには出典のカード番号を付けます。",
        "- `index.md` と `maps\\` から話題と年表をたどれます。",
        "",
        "## 消し方",
        "- この KB のフォルダを丸ごと削除すれば消えます。元の文書は変わりません。",
        "",
    ])
    agents = "\n".join([
        "# この KB を読む AI の決まり",
        "",
        "1. まず `core\\` を読む(who-i-am・work・interests・rules・now・writing-voice)。",
        "2. 答えの文ごとに、出典のカード番号(例 `[c-0123]`)を付ける。",
        "3. KB に無いことは「無い」と断る。推測で埋めない。",
        "4. 個人情報(住所・電話・メール・口座など)を外に出さない。",
        "5. 元の文書は読むだけ。KB の外には書かない。",
        "",
    ])
    sink.write_text(kb / "README.md", readme)
    sink.write_text(kb / "AGENTS.md", agents)
    sink.write_text(kb / "CLAUDE.md", "@AGENTS.md\n")
