"""S2 の「コードで数える」部分（モデルは使わない）。見出しの木・表の数・コードらしい文字列・文書どうしの共通のコード。"""
from __future__ import annotations

import json
import random
import re
import unicodedata
from collections import Counter
from pathlib import Path

from ragkit.safe_text import as_data, one_line

# 「大文字+ハイフン+数字」の類（F-101・HP-200・NT-2026-001・PRT-12A など）。前後が英数字・ハイフンなら拾わない
CODE_LIKE = re.compile(r"(?<![A-Za-z0-9-])[A-Z]{1,6}(?:-[A-Z0-9]{1,6}){1,3}(?![A-Za-z0-9-])")
HAS_DIGIT = re.compile(r"\d")

PROFILER_INPUT_CAP = 30000
SECTION_SAMPLES = 5


def nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "")


def load_blocks(extract_dir, doc_id: str) -> list[dict]:
    p = Path(extract_dir) / f"{doc_id}.blocks.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def code_like_counts(blocks: list[dict]) -> Counter:
    c: Counter = Counter()
    for b in blocks:
        for m in CODE_LIKE.finditer(nfkc(b.get("text", ""))):
            if HAS_DIGIT.search(m.group(0)):
                c[m.group(0)] += 1
    return c


def heading_outline(blocks: list[dict]) -> list[dict]:
    return [{"level": b.get("level", 0), "number": b.get("number"), "text": b["text"], "page": b.get("page")}
            for b in blocks if b.get("kind") == "heading"]


def table_header_rows(blocks: list[dict]) -> list[str]:
    out = []
    for b in blocks:
        if b.get("kind") == "table":
            first = (b.get("text") or "").splitlines()[:1]
            out.append(first[0] if first else "")
    return out


def sections(blocks: list[dict]) -> list[dict]:
    """見出しごとの節 {heading, page, text}。見出しの前の本文は heading=""。"""
    secs: list[dict] = []
    cur = {"heading": "", "page": 1, "text": []}
    for b in blocks:
        if b.get("kind") == "heading":
            if cur["text"] or cur["heading"]:
                secs.append(cur)
            cur = {"heading": b["text"], "page": b.get("page", 1), "text": []}
        else:
            cur["text"].append(b.get("text", ""))
    if cur["text"] or cur["heading"]:
        secs.append(cur)
    return [{"heading": s["heading"], "page": s["page"], "text": "\n".join(s["text"])} for s in secs]


def doc_stats(blocks: list[dict]) -> dict:
    heads = heading_outline(blocks)
    secs = sections(blocks)
    return {
        "chars": sum(len(b.get("text", "")) for b in blocks),
        "heading_depth": max([h["level"] for h in heads] or [0]),
        "headings": len(heads),
        "tables": sum(1 for b in blocks if b.get("kind") == "table"),
        "avg_section_chars": round(sum(len(s["text"]) for s in secs) / len(secs)) if secs else 0,
        "code_like_top": code_like_counts(blocks).most_common(50),
    }


def shared_codes(extract_dir, doc_ids: list[str]) -> dict:
    """{"codes": {code: [doc_id...]}（2文書以上に出るもの）, "pairs": [{"a","b","codes":[...]}]}。"""
    by_code: dict[str, set[str]] = {}
    for d in doc_ids:
        for code in code_like_counts(load_blocks(extract_dir, d)):
            by_code.setdefault(code, set()).add(d)
    shared = {c: sorted(ds) for c, ds in sorted(by_code.items()) if len(ds) >= 2}
    pair_codes: dict[tuple[str, str], list[str]] = {}
    for c, ds in shared.items():
        for i in range(len(ds)):
            for j in range(i + 1, len(ds)):
                pair_codes.setdefault((ds[i], ds[j]), []).append(c)
    pairs = [{"a": a, "b": b, "codes": cs} for (a, b), cs in sorted(pair_codes.items())]
    return {"codes": shared, "pairs": pairs}


def context_around(blocks: list[dict], code: str, width: int = 300) -> str:
    for b in blocks:
        t = nfkc(b.get("text", ""))
        i = t.find(code)
        if i >= 0:
            return t[max(0, i - width // 2): i + width // 2]
    return ""


def _fit(parts: list[str], cap: int) -> str:
    out, n = [], 0
    for p in parts:
        if n + len(p) + 1 > cap:
            room = cap - n - 1
            if room > 80:
                out.append(p[:room])
            break
        out.append(p)
        n += len(p) + 1
    return "\n".join(out)


def build_profiler_input(doc: dict, blocks: list[dict], attempt: int = 0, seed: int = 20261129,
                         cap: int = PROFILER_INPUT_CAP) -> str:
    """文書プロファイラに渡す文。最初の 3ページ・見出し全部・表の見出し行・抜き取った節 5つ・コードらしい文字列上位 50。cap 字まで。
    attempt は長い文書の追加の読みで、節の抜き取りを変える。"""
    stats = doc_stats(blocks)
    first_pages = [b for b in blocks if (b.get("page") or 1) <= 3]
    first = "\n".join(b.get("text", "") for b in first_pages)[:8000]
    heads = "\n".join(f"{'  ' * max(0, h['level'] - 1)}{h['number'] or ''} {h['text']}（p.{h['page']}）"
                      for h in heading_outline(blocks))
    tables = "\n".join(table_header_rows(blocks))
    secs = [s for s in sections(blocks) if s["text"].strip()]
    rnd = random.Random(f"{seed}:{doc['doc_id']}:{attempt}")
    picked = rnd.sample(secs, min(SECTION_SAMPLES, len(secs))) if secs else []
    sample = "\n\n".join(f"[{s['heading']}（p.{s['page']}）]\n{s['text'][:1500]}" for s in picked)
    codes = ", ".join(f"{c}×{n}" for c, n in stats["code_like_top"])
    head = (f"文書: doc_id={one_line(doc['doc_id'], 80)} ／ ファイル={one_line(doc.get('file', ''), 200)}"
            f" ／ {doc.get('pages', '?')}ページ ／ {stats['chars']}字")
    # 順に優先。字数が足りなければ後ろから切る。本文の </documents> は区切りにならない。
    sections_txt = [
        head,
        "<documents>\n## 見出しの一覧\n" + as_data(heads) + "\n## 表の見出し行\n" + as_data(tables),
        "## コードらしい文字列の上位（コードで数えた）\n" + as_data(codes),
        "## 最初の 3ページ\n" + as_data(first),
        "## 抜き取った節\n" + as_data(sample) + "\n</documents>",
    ]
    return _fit(sections_txt, cap)
