"""Heading chunks and fixed windows. Tables stay inside the section they belong to."""
from __future__ import annotations

import re

from .config import Config

_HEAD = re.compile(r"^(#{1,6})\s+(.*?)\s*$")
_PAGE = re.compile(r"^<!--\s*page:\s*(\d+)\s*-->\s*$")


def _split_long(text: str, max_chars: int, overlap: int) -> list[str]:
    text = text.strip()
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    parts = []
    start = 0
    n = len(text)
    while start < n:
        end = min(n, start + max_chars)
        if end < n:
            window = text[start:end]
            cut = max(window.rfind("。"), window.rfind("\n"), window.rfind("！"), window.rfind("？"))
            if cut >= max_chars // 2:
                end = start + cut + 1
        piece = text[start:end].strip()
        if piece:
            parts.append(piece)
        if end >= n:
            break
        nxt = end - overlap if overlap else end
        start = nxt if nxt > start else start + 1
    return parts


def _heading_sections(text: str) -> list[dict]:
    page = 1
    stack: list[tuple[int, str]] = []
    heading = ""
    section = ""
    buf: list[str] = []
    sections: list[dict] = []

    def flush() -> None:
        body = "\n".join(buf).strip()
        if body:
            sections.append({"heading": heading, "section": section, "page": page, "text": body})

    for line in text.split("\n"):
        stripped = line.strip()
        page_match = _PAGE.match(stripped)
        if page_match:
            page = int(page_match.group(1))
            continue
        head_match = _HEAD.match(line)
        if head_match:
            flush()
            buf = []
            level = len(head_match.group(1))
            title = head_match.group(2).strip()
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            heading = title
            section = " > ".join(title for _, title in stack)
            continue
        buf.append(line)
    flush()
    return sections


def chunk_document(source: str, text: str, cfg: Config) -> list[dict]:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if cfg.chunk_mode == "fixed":
        # Drop page markers from the body but remember the page at each line.
        page = 1
        lines = []
        line_pages = []
        heading = ""
        for line in text.split("\n"):
            page_match = _PAGE.match(line.strip())
            if page_match:
                page = int(page_match.group(1))
                continue
            head_match = _HEAD.match(line)
            if head_match:
                heading = head_match.group(2).strip()
            lines.append(line)
            line_pages.append((page, heading))
        body = "\n".join(lines)
        pieces = _split_long(body, cfg.max_chars, cfg.overlap_chars)
        chunks = []
        cursor = 0
        for piece in pieces:
            at = body.find(piece, cursor)
            if at < 0:
                at = cursor
            line_no = body[:at].count("\n")
            page_no, head = line_pages[min(line_no, len(line_pages) - 1)] if line_pages else (1, "")
            chunks.append({"heading": head, "section": head, "page": page_no, "text": piece})
            cursor = at + max(len(piece) - cfg.overlap_chars, 1)
        return _number(source, chunks)

    chunks = []
    for section in _heading_sections(text):
        for piece in _split_long(section["text"], cfg.max_chars, cfg.overlap_chars):
            chunks.append({
                "heading": section["heading"],
                "section": section["section"],
                "page": section["page"],
                "text": piece,
            })
    if not chunks and text.strip():
        for piece in _split_long(text, cfg.max_chars, cfg.overlap_chars):
            chunks.append({"heading": "", "section": "", "page": 1, "text": piece})
    return _number(source, chunks)


def _number(source: str, chunks: list[dict]) -> list[dict]:
    out = []
    for i, chunk in enumerate(chunks):
        out.append({
            "id": f"{source}#{i:04d}",
            "source": source,
            "heading": chunk["heading"],
            "section": chunk["section"],
            "page": int(chunk["page"]),
            "text": chunk["text"],
        })
    return out


def read_docs(root, cfg: Config) -> tuple[list[tuple[str, str]], list[str]]:
    from pathlib import Path

    root = Path(root)
    docs = []
    warnings = []
    if not root.exists():
        return docs, [f"資料フォルダがありません: {root.name}"]
    files = [p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in {".md", ".markdown", ".txt"}]
    for path in sorted(files):
        if any(part.startswith(".") for part in path.relative_to(root).parts):
            continue
        size_mb = path.stat().st_size / (1024 * 1024)
        rel = path.relative_to(root).as_posix()
        if size_mb > cfg.max_file_mb:
            warnings.append(f"大きすぎるので飛ばした ({size_mb:.1f}MB > {cfg.max_file_mb}MB): {rel}")
            continue
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\r", "\n")
        docs.append((rel, text))
    return docs, warnings
