"""PDF → ブロック（見出し・段落・表）。pdfplumber だけを使う（PyMuPDF は AGPL なので使わない）。

- 見出し: 本文の最頻フォントサイズより十分大きい行、または「1.」「1.2」のような番号つきで太字の短い行。
- 表: pdfplumber の表検出 → Markdown 表。表の範囲の文字は本文から外す（二重に入れない）。
- 上下の余白（header_margin）にある行（ページ番号・ヘッダ）は捨てる。
- ページ番号は最後まで持つ（引用に使う）。
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber

NUM_HEAD = re.compile(r"^(\d+(?:\.\d+)*)[\.．、]?\s+(\S.*)$")
BULLET = re.compile(r"^[•・●○■\-–]\s*")


@dataclass
class Block:
    kind: str          # heading | para | table
    text: str
    page: int
    level: int = 0     # heading のみ。1=章, 2=節, 3=項
    number: str | None = None


@dataclass
class ExtractedDoc:
    file_name: str
    title: str
    sha256: str
    n_pages: int
    first_page_text: str
    blocks: list[Block] = field(default_factory=list)


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def join_wrap(a: str, b: str) -> str:
    """折り返し行をつなぐ。英数字どうしの間だけ空白を入れる（日本語は詰める）。"""
    if a and b and re.match(r"[A-Za-z0-9]", a[-1]) and re.match(r"[A-Za-z0-9]", b[0]):
        return a + " " + b
    return a + b


def table_to_md(rows) -> str:
    rows = [[re.sub(r"(?<=[A-Za-z0-9.])\n(?=[A-Za-z0-9])", " ", c or "").replace("\n", "").strip() for c in r] for r in rows]
    rows = [r for r in rows if any(c for c in r)]
    if not rows:
        return ""
    keep = [j for j in range(len(rows[0])) if any(j < len(r) and r[j] for r in rows)]
    rows = [[r[j] if j < len(r) else "" for j in keep] for r in rows]
    if len(rows) == 1:
        r = rows[0]
        return " / ".join(f"{r[i]}: {r[i + 1]}" for i in range(0, len(r) - 1, 2)) or " ".join(r)
    head, body = rows[0], rows[1:]
    md = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    md += ["| " + " | ".join(r) + " |" for r in body]
    return "\n".join(md)


def _line_size(line) -> float:
    return max((c.get("size", 0) for c in line["chars"]), default=0)


def _is_bold(line) -> bool:
    for c in line["chars"]:
        f = (c.get("fontname") or "").lower()
        if "bold" in f or "black" in f or "heavy" in f or f.endswith("-b") or f.endswith("b"):
            return True
    return False


def _body_size(pages) -> float:
    cnt: Counter = Counter()
    for p in pages:
        for c in p.chars:
            cnt[round(c.get("size", 0), 1)] += 1
    return cnt.most_common(1)[0][0] if cnt else 10.0


def _in_any(obj, boxes) -> bool:
    cx, cy = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2
    return any(b[0] <= cx <= b[2] and b[1] <= cy <= b[3] for b in boxes)


def extract_pdf(path, *, header_margin: float = 40.0, body_ratio: float = 1.12) -> ExtractedDoc:
    path = Path(path)
    raw = path.read_bytes()
    pl = pdfplumber.open(str(path))
    try:
        meta_title = (pl.metadata or {}).get("Title")
    except Exception:  # noqa: BLE001
        meta_title = None
    title = (meta_title or "").strip() or nfc(path.stem)
    first = (pl.pages[0].extract_text() or "") if pl.pages else ""
    body = _body_size(pl.pages)
    doc = ExtractedDoc(nfc(path.name), title, hashlib.sha256(raw).hexdigest(), len(pl.pages), first)

    # 見出しサイズの段階（大きい順）。番号つき見出しの深さが優先、無ければこの順位でレベルを決める
    big: Counter = Counter()
    for p in pl.pages:
        for c in p.chars:
            s = round(c.get("size", 0), 1)
            if s >= body * body_ratio:
                big[s] += 1
    size_levels = {s: i + 1 for i, s in enumerate(sorted(big, reverse=True))}

    for pno, page in enumerate(pl.pages, start=1):
        items = []
        boxes = []
        for tb in page.find_tables():
            md = table_to_md(tb.extract())
            if md:
                items.append((tb.bbox[1], Block("table", md, pno)))
                boxes.append(tb.bbox)
        fp = page.filter(lambda o: o.get("object_type") != "char" or not _in_any(o, boxes)) if boxes else page
        cur = None
        cur_bottom = None
        cur_size = body
        for ln in fp.extract_text_lines(return_chars=True, strip=True):
            text = ln["text"].strip()
            if not text or ln["top"] < header_margin or ln["bottom"] > page.height - header_margin:
                continue
            size = _line_size(ln)
            m = NUM_HEAD.match(text)
            is_big = size >= body * body_ratio
            is_num_head = bool(m) and len(text) <= 60 and _is_bold(ln) and not text.endswith("。")
            if is_big or is_num_head:
                if m:
                    num, ttl = m.group(1), m.group(2)
                    level = min(num.count(".") + 1, 3)
                else:
                    num, ttl = None, text
                    level = size_levels.get(round(size, 1), 1)
                items.append((ln["top"], Block("heading", ttl, pno, level, num)))
                cur = None
                cur_bottom = None
                continue
            gap = (ln["top"] - cur_bottom) if cur_bottom is not None else 999
            if cur is not None and not BULLET.match(text) and gap < max(cur_size * 0.7, 4):
                cur.text = join_wrap(cur.text, text)
            else:
                cur = Block("para", text, pno)
                items.append((ln["top"], cur))
            cur_bottom, cur_size = ln["bottom"], size
        items.sort(key=lambda it: it[0])
        doc.blocks.extend(b for _, b in items)
    pl.close()
    return doc
