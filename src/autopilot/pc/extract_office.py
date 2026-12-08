"""Office(docx・pptx・xlsx)の本文と作成者を、標準ライブラリだけで読む(設計 1章・3.2・5章)。

- ファイルは safe_fs.open_ro で開き、その file オブジェクトを zipfile に渡す(パスは渡さない)。
- 展開後の合計(ZipInfo.file_size の合計)が max_unzipped を超えたら、読む前に TooLarge。
  読みながら実際のバイト数も数え、超えたら TooLarge(宣言のうそ・zip 爆弾対策)。
- 壊れた zip・XML・足りない部品は BadOffice。
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path

from . import safe_fs

MAX_UNZIPPED = 50 * 1024 * 1024
_CHUNK = 64 * 1024
_KINDS = {".docx": "docx", ".pptx": "pptx", ".xlsx": "xlsx"}


class TooLarge(ValueError):
    """展開後が大きすぎる。"""


class BadOffice(ValueError):
    """zip・XML が壊れている、または Office の形ではない。"""


def _local(tag) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


class _Reader:
    def __init__(self, z: zipfile.ZipFile, limit: int):
        self.z = z
        self.limit = limit
        self.used = 0
        self.names = set(z.namelist())

    def check_declared(self) -> None:
        total = sum(zi.file_size for zi in self.z.infolist())
        if total > self.limit:
            raise TooLarge(f"展開後が大きすぎる: {total} > {self.limit}")

    def has(self, name: str) -> bool:
        return name in self.names

    def read(self, name: str) -> bytes:
        if name not in self.names:
            raise BadOffice(f"部品が無い: {name}")
        out = bytearray()
        try:
            with self.z.open(name) as fp:
                while True:
                    b = fp.read(_CHUNK)
                    if not b:
                        break
                    self.used += len(b)
                    if self.used > self.limit:
                        raise TooLarge(f"読んだ量が大きすぎる: {self.used} > {self.limit}")
                    out += b
        except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, OSError) as e:
            raise BadOffice(f"部品を読めない: {name}: {type(e).__name__}") from e
        return bytes(out)

    def xml(self, name: str) -> ET.Element:
        data = self.read(name)
        try:
            return ET.fromstring(data)
        except ET.ParseError as e:
            raise BadOffice(f"XML が壊れている: {name}") from e


def _open_zip(f) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(f)
    except (zipfile.BadZipFile, EOFError, OSError, ValueError) as e:
        raise BadOffice(f"zip ではない: {type(e).__name__}") from e


def _numbered(names, pattern: str) -> list[tuple[int, str]]:
    rx = re.compile(pattern)
    found = []
    for n in names:
        m = rx.fullmatch(n)
        if m:
            found.append((int(m.group(1)), n))
    return sorted(found)


def _creator(rd: _Reader) -> str | None:
    if not rd.has("docProps/core.xml"):
        return None
    root = rd.xml("docProps/core.xml")
    for el in root.iter():
        if _local(el.tag) == "creator":
            t = (el.text or "").strip()
            return t or None
    return None


# ---- docx
def _para_text(p: ET.Element) -> str:
    parts = []
    for el in p.iter():
        n = _local(el.tag)
        if n == "t" and el.text:
            parts.append(el.text)
        elif n == "tab":
            parts.append("\t")
    return "".join(parts)


def _docx_lines(node: ET.Element, out: list[str]) -> None:
    for ch in node:
        n = _local(ch.tag)
        if n == "p":
            out.append(_para_text(ch))
        elif n == "tbl":
            for tr in ch.iter():
                if _local(tr.tag) != "tr":
                    continue
                cells = []
                for tc in tr:
                    if _local(tc.tag) == "tc":
                        cells.append(" ".join(_para_text(p) for p in tc.iter() if _local(p.tag) == "p"))
                out.append("\t".join(cells))
        elif n in ("body", "sdt", "sdtContent", "customXml", "ins", "smartTag"):
            _docx_lines(ch, out)


def _docx(rd: _Reader) -> tuple[str, int]:
    root = rd.xml("word/document.xml")
    out: list[str] = []
    _docx_lines(root, out)
    return "\n".join(out), 1


# ---- pptx
def _pptx(rd: _Reader) -> tuple[str, int]:
    slides = _numbered(rd.names, r"ppt/slides/slide(\d+)\.xml")
    if not slides:
        raise BadOffice("スライドが無い")
    blocks = []
    for n, name in slides:
        root = rd.xml(name)
        lines = [f"## スライド {n}"]
        for p in root.iter():
            if _local(p.tag) == "p":
                t = "".join(e.text or "" for e in p.iter() if _local(e.tag) == "t")
                if t:
                    lines.append(t)
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks), len(slides)


# ---- xlsx
def _shared_strings(rd: _Reader) -> list[str]:
    if not rd.has("xl/sharedStrings.xml"):
        return []
    root = rd.xml("xl/sharedStrings.xml")
    out = []
    for si in root:
        if _local(si.tag) != "si":
            continue
        buf = []
        for ch in si:
            n = _local(ch.tag)
            if n == "t":
                buf.append(ch.text or "")
            elif n == "r":
                buf.extend(e.text or "" for e in ch if _local(e.tag) == "t")
        out.append("".join(buf))
    return out


def _col_index(ref: str) -> int | None:
    m = re.match(r"([A-Za-z]+)", ref or "")
    if not m:
        return None
    n = 0
    for c in m.group(1).upper():
        n = n * 26 + (ord(c) - 64)
    return n - 1


def _cell_value(c: ET.Element, shared: list[str]) -> str:
    t = c.get("t")
    v = None
    isel = None
    for ch in c:
        n = _local(ch.tag)
        if n == "v":
            v = ch.text or ""
        elif n == "is":
            isel = ch
    if t == "inlineStr" and isel is not None:
        return "".join(e.text or "" for e in isel.iter() if _local(e.tag) == "t")
    if v is None:
        return ""
    if t == "s":
        try:
            return shared[int(v)]
        except (ValueError, IndexError):
            return ""
    return v


def _xlsx(rd: _Reader) -> tuple[str, int]:
    sheets = _numbered(rd.names, r"xl/worksheets/sheet(\d+)\.xml")
    if not sheets:
        raise BadOffice("シートが無い")
    shared = _shared_strings(rd)
    blocks = []
    for n, name in sheets:
        root = rd.xml(name)
        lines = [f"## シート {n}"]
        for row in root.iter():
            if _local(row.tag) != "row":
                continue
            vals: list[str] = []
            for c in row:
                if _local(c.tag) != "c":
                    continue
                idx = _col_index(c.get("r", ""))
                if idx is not None:
                    while len(vals) < idx:
                        vals.append("")
                vals.append(_cell_value(c, shared))
            while vals and vals[-1] == "":
                vals.pop()
            if vals:
                lines.append("\t".join(vals))
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks), len(sheets)


_EXTRACT = {"docx": _docx, "pptx": _pptx, "xlsx": _xlsx}


def extract_office(path, max_unzipped: int = MAX_UNZIPPED, max_chars: int | None = None) -> dict:
    kind = _KINDS.get(Path(path).suffix.lower())
    if kind is None:
        raise BadOffice(f"未対応の拡張子: {Path(path).suffix}")
    with safe_fs.open_ro(path) as f:
        z = _open_zip(f)
        try:
            rd = _Reader(z, max_unzipped)
            rd.check_declared()
            text, parts = _EXTRACT[kind](rd)
            author = _creator(rd)
        finally:
            z.close()
    if max_chars is not None:
        text = text[:max(0, max_chars)]
    return {"kind": kind, "text": text, "author": author, "parts": parts}


def author_of(path) -> str | None:
    """docProps/core.xml の作成者だけを読む。"""
    with safe_fs.open_ro(path) as f:
        z = _open_zip(f)
        try:
            return _creator(_Reader(z, MAX_UNZIPPED))
        finally:
            z.close()
