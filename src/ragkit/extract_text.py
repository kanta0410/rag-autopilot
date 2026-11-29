"""Markdown・テキスト → ブロック。PDF と同じ `Block`（heading / para / table・ページ）にそろえる。

- UTF-8 で読む（BOM があれば外す）。`\r\n` と `\r` を `\n` にそろえてから数える・切る（Windows と macOS で同じ結果）。
- 「ページ」は疑似ページ: ブロックの手前までの字数 ÷ 3,000 + 1。
- Markdown: `#` 見出し・`|` 表（1ブロック）・コードの囲み（1ブロック・切らない）・空行で段落。
- テキスト: 空行で段落。1行だけの段落で、番号つき（`1.` `1.2`）か「第N章」で始まるものは見出し。
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .extract import NUM_HEAD, Block, ExtractedDoc, nfc

PAGE_CHARS = 3000

MD_HEAD = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
FENCE = re.compile(r"^\s*(```|~~~)")
TXT_CHAPTER = re.compile(r"^第[0-9０-９一二三四五六七八九十]+[章節]\s*\S*")


def normalize_text(raw: bytes) -> str:
    """バイト列 → LF にそろえた文字列（BOM は外す）。"""
    text = raw.decode("utf-8-sig", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _paginate(blocks: list, page_chars: int) -> int:
    """各ブロックにページ（疑似）を振る。返り値はページ数。"""
    pos = 0
    last = 1
    for b in blocks:
        b.page = pos // page_chars + 1
        last = b.page
        pos += len(b.text) + 1
    return last if blocks else 0


def _heading(text: str, level: int) -> Block:
    m = NUM_HEAD.match(text)
    if m:
        return Block("heading", m.group(2), 0, min(m.group(1).count(".") + 1, 3), m.group(1))
    return Block("heading", text, 0, min(level, 3), None)


def parse_markdown(text: str) -> list:
    blocks: list = []
    para: list = []
    lines = text.split("\n")
    i = 0

    def flush():
        if para:
            blocks.append(Block("para", "\n".join(para), 0))
            para.clear()

    while i < len(lines):
        line = lines[i]
        fm = FENCE.match(line)
        if fm:
            flush()
            mark, buf = fm.group(1), [line]
            i += 1
            while i < len(lines):
                buf.append(lines[i])
                if lines[i].strip().startswith(mark):
                    i += 1
                    break
                i += 1
            blocks.append(Block("para", "\n".join(buf), 0))
            continue
        if line.lstrip().startswith("|"):
            flush()
            buf = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                buf.append(lines[i].strip())
                i += 1
            blocks.append(Block("table", "\n".join(buf), 0))
            continue
        hm = MD_HEAD.match(line)
        if hm:
            flush()
            blocks.append(_heading(hm.group(2).strip(), len(hm.group(1))))
        elif not line.strip():
            flush()
        else:
            para.append(line.rstrip())
        i += 1
    flush()
    return blocks


def parse_plain(text: str) -> list:
    blocks: list = []
    for chunk in re.split(r"\n[ \t]*\n", text):
        lines = [x.rstrip() for x in chunk.split("\n") if x.strip()]
        if not lines:
            continue
        if len(lines) == 1:
            one = lines[0].strip()
            m = NUM_HEAD.match(one)
            if len(one) <= 60 and not one.endswith("。") and (m or TXT_CHAPTER.match(one)):
                blocks.append(_heading(one, 1) if m else Block("heading", one, 0, 1, None))
                continue
        blocks.append(Block("para", "\n".join(lines), 0))
    return blocks


def extract_text_file(path, *, kind: str | None = None, page_chars: int = PAGE_CHARS) -> ExtractedDoc:
    """.md / .markdown / .txt を ExtractedDoc にする。sha256 は元のバイトのまま。"""
    path = Path(path)
    raw = path.read_bytes()
    text = normalize_text(raw)
    kind = kind or ("markdown" if path.suffix.lower() in (".md", ".markdown") else "text")
    blocks = parse_markdown(text) if kind == "markdown" else parse_plain(text)
    n_pages = _paginate(blocks, page_chars)
    title = next((b.text for b in blocks if b.kind == "heading" and b.level == 1), "") or nfc(path.stem)
    doc = ExtractedDoc(nfc(path.name), title, hashlib.sha256(raw).hexdigest(), n_pages, text[:500])
    doc.blocks = blocks
    return doc
