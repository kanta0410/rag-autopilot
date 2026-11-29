"""Light query rewrite: NFKC plus alias append. No extra model."""
from __future__ import annotations

from .tokenize import normalize


def rewrite_query(question: str, aliases: dict[str, str], enabled: bool) -> str:
    text = normalize(question or "").strip()
    if not enabled or not aliases:
        return text
    extra = []
    for src, dst in aliases.items():
        src_n = normalize(str(src))
        dst_n = normalize(str(dst)).strip()
        if src_n and src_n in text and dst_n and dst_n not in text:
            extra.append(dst_n)
    if extra:
        text = text + " " + " ".join(extra)
    return text
