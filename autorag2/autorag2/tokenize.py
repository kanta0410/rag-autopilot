"""Japanese-aware tokens: codes, ASCII words, and CJK character trigrams."""
from __future__ import annotations

import re
import unicodedata

CODE_RE = re.compile(r"[A-Za-z]{1,6}-\d{2,4}(?:-\d{2,4}|[A-Za-z])?")
_WORD_RE = re.compile(r"[a-z]{1,6}-\d{2,4}(?:-\d{2,4}|[a-z])?|[a-z0-9]+")
_KATA_RE = re.compile(r"[\u30a0-\u30ffー]{2,}")
_KANJI_RE = re.compile(r"[\u3400-\u9fff]+")
_HIRA_RE = re.compile(r"[\u3040-\u309f]{2,}")


def normalize(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "")


def find_codes(text: str) -> list[str]:
    found = []
    for match in CODE_RE.finditer(normalize(text)):
        code = match.group(0)
        if code not in found:
            found.append(code)
    return found


def contains_code(text: str, code: str) -> bool:
    hay = normalize(text)
    needle = normalize(code)
    return re.search(rf"(?<![A-Za-z0-9]){re.escape(needle)}(?![A-Za-z0-9])", hay) is not None


def tokenize(text: str) -> list[str]:
    raw = normalize(text).lower()
    tokens = [m.group(0) for m in _WORD_RE.finditer(raw)]
    # Keep scripts apart so a particle does not glue onto a word ("ボルトは" -> ボルト).
    tokens.extend(_KATA_RE.findall(raw))
    for run in _KANJI_RE.findall(raw):
        tokens.append(run)
        if len(run) >= 2:
            tokens.extend(run[i:i + 2] for i in range(len(run) - 1))
    for run in _HIRA_RE.findall(raw):
        tokens.extend(run[:i] for i in range(2, len(run) + 1))
    return tokens


def unique(tokens: list[str]) -> list[str]:
    out = []
    seen = set()
    for token in tokens:
        if token not in seen:
            seen.add(token)
            out.append(token)
    return out
