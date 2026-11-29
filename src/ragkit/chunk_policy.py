"""チャンク方針（chunking.yaml）の読み込み・検査・単位ごとの切り方。

方針が無い、または既定のままなら、chunk.py は rag-kit と 1字も違わないチャンクを返す。
単位: heading | fixed | page | table_row | qa_pair
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from .extract import Block

UNITS = ("heading", "fixed", "page", "table_row", "qa_pair")
TABLES = ("whole", "row_with_header")
PART_KEYS = {"unit", "max_chars", "overlap_sentences", "table", "path_prefix", "merge_short_below", "sticky_code_kinds"}
TOP_KEYS = {"version", "name", "default", "by_doc_type"}

# max_chars=None は domain.max_chunk_chars、sticky_code_kinds=None は domain.name_only_kinds（rag-kit の既定）
DEFAULT_PART = {"unit": "heading", "max_chars": None, "overlap_sentences": 1, "table": "whole",
                "path_prefix": True, "merge_short_below": 0, "sticky_code_kinds": None}

_SENT = re.compile(r"(?<=[。.!?！？])\s*")
_Q = re.compile(r"^\s*(?:Q|Ｑ|質問|問)\s*[0-9０-９]*\s*[.:：．、)）]?\s*", re.I)
_A = re.compile(r"^\s*(?:A|Ａ|回答|答)\s*[0-9０-９]*\s*[.:：．、)）]?\s*", re.I)


def default_policy() -> dict:
    return {"version": 1, "name": "legacy", "default": dict(DEFAULT_PART), "by_doc_type": {}}


def _check_part(p, where: str, errs: list) -> None:
    if not isinstance(p, dict):
        errs.append(f"{where}: 辞書ではない")
        return
    for k in p:
        if k not in PART_KEYS:
            errs.append(f"{where}.{k}: 知らないキー")
    if "unit" in p and p["unit"] not in UNITS:
        errs.append(f"{where}.unit: {p['unit']!r} は {list(UNITS)} のどれでもない")
    if "table" in p and p["table"] not in TABLES:
        errs.append(f"{where}.table: {p['table']!r} は {list(TABLES)} のどれでもない")
    if "max_chars" in p and p["max_chars"] is not None:
        v = p["max_chars"]
        if not isinstance(v, int) or isinstance(v, bool) or v < 50:
            errs.append(f"{where}.max_chars: 50 以上の整数")
    for k in ("overlap_sentences", "merge_short_below"):
        if k in p and (not isinstance(p[k], int) or isinstance(p[k], bool) or p[k] < 0):
            errs.append(f"{where}.{k}: 0 以上の整数")
    if "path_prefix" in p and not isinstance(p["path_prefix"], bool):
        errs.append(f"{where}.path_prefix: true か false")
    if "sticky_code_kinds" in p and p["sticky_code_kinds"] is not None:
        v = p["sticky_code_kinds"]
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            errs.append(f"{where}.sticky_code_kinds: 文字列のリスト")


def validate_policy(d: dict) -> list[str]:
    """誤りの一覧（空なら合格）。"""
    errs: list[str] = []
    if not isinstance(d, dict):
        return ["方針が辞書ではない"]
    for k in d:
        if k not in TOP_KEYS:
            errs.append(f"知らないキー {k}")
    if "version" in d and d["version"] != 1:
        errs.append("version: 1 のみ")
    if "name" in d and not isinstance(d["name"], str):
        errs.append("name: 文字列")
    if "default" in d:
        _check_part(d["default"], "default", errs)
    bd = d.get("by_doc_type", {})
    if bd is None:
        bd = {}
    if not isinstance(bd, dict):
        errs.append("by_doc_type: 辞書")
    else:
        for t, p in bd.items():
            _check_part(p, f"by_doc_type.{t}", errs)
    return errs


def _normalize(d: dict) -> dict:
    out = default_policy()
    out["version"] = d.get("version", 1)
    out["name"] = d.get("name", "custom")
    out["default"].update(d.get("default") or {})
    out["by_doc_type"] = {t: dict(p) for t, p in (d.get("by_doc_type") or {}).items()}
    return out


_cache: dict = {}


def policy_path(domain_source: str | os.PathLike | None = None) -> Path | None:
    env = os.environ.get("RAGKIT_CHUNKING")
    if env:
        return Path(env)
    from .domain import resolve_path
    p = Path(domain_source) if domain_source else resolve_path()
    cand = p.parent / "chunking.yaml"
    return cand if cand.exists() else None


def load_policy(path=None) -> dict:
    """path か RAGKIT_CHUNKING か domain/chunking.yaml。無ければ rag-kit の既定と同じ動きになる方針。"""
    p = Path(path) if path else policy_path()
    if p is None or not p.exists():
        if path:
            raise FileNotFoundError(str(path))
        return default_policy()
    key = (str(p), p.stat().st_mtime_ns, p.stat().st_size)
    if key in _cache:
        return _cache[key]
    from .safe_text import load_yaml
    d = load_yaml(p.read_text(encoding="utf-8")) or {}
    errs = validate_policy(d)
    if errs:
        raise ValueError(f"{p}: " + " / ".join(errs))
    _cache.clear()
    _cache[key] = _normalize(d)
    return _cache[key]


def effective(policy: dict, doc_type: str, domain) -> dict:
    """文書の種類で上書きした設定。max_chars・sticky_code_kinds の None は domain の値で埋める。"""
    e = dict(DEFAULT_PART)
    e.update(policy.get("default") or {})
    e.update((policy.get("by_doc_type") or {}).get(doc_type) or {})
    if e["max_chars"] is None:
        e["max_chars"] = domain.max_chunk_chars
    if e["sticky_code_kinds"] is None:
        e["sticky_code_kinds"] = list(domain.name_only_kinds)
    return e


# ---------- 切り方 ----------
def sentences(text: str) -> list[str]:
    return [s for s in _SENT.split(text) if s]


def hard_cut(blocks: list, max_chars: int) -> list:
    """fixed 用: 1文が上限を超えるときも、上限ちょうどで切る（字は落とさない）。"""
    out = []
    for b in blocks:
        if b.kind != "para" or len(b.text) <= max_chars:
            out.append(b)
            continue
        for i in range(0, len(b.text), max_chars):
            out.append(Block("para", b.text[i:i + max_chars], b.page))
    return out


def table_rows(text: str):
    """Markdown 表を (見出し2行, [行...]) に。行が 1つも無い・表の形でないなら None。CRLF も受ける。"""
    lines = [ln for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    if len(lines) < 3 or not lines[0].startswith("|") or not lines[1].startswith("|") or "---" not in lines[1]:
        return None
    rows = [ln for ln in lines[2:] if ln.strip()]
    return (lines[0], lines[1]), rows


def row_parts(block: Block, with_header: bool) -> list:
    """表を 1行ずつの塊に。with_header なら各塊に見出し行を付ける。表の形でなければ丸ごと。"""
    tr = table_rows(block.text)
    if tr is None:
        return [[block]]
    head, rows = tr
    if not rows:
        return [[block]]
    return [[Block("table", ("\n".join(head) + "\n" if with_header else "") + r, block.page)] for r in rows]


def qa_groups(blocks: list) -> list | None:
    """Q:/A: の組ごとのブロック列。質問の印が無ければ None（呼び手が heading の切り方に戻す）。"""
    if not any(b.kind == "para" and _Q.match(b.text) for b in blocks):
        return None
    groups, cur = [], []
    for b in blocks:
        if b.kind == "para" and _Q.match(b.text) and cur and any(_A.match(x.text) for x in cur if x.kind == "para"):
            groups.append(cur)
            cur = []
        cur.append(b)
    if cur:
        groups.append(cur)
    return groups


def group_by_page(blocks: list) -> list:
    groups, cur, pg = [], [], None
    for b in blocks:
        if cur and b.page != pg:
            groups.append(cur)
            cur = []
        cur.append(b)
        pg = b.page
    if cur:
        groups.append(cur)
    return groups
