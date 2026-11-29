"""ドメイン設定の下書きの検査・修正・保存（DESIGN 4章 S2・13章）。`validate_domain` は S2 と S7 の両方が呼ぶ。

検査（コード）: 正規表現がコンパイルできる / code_patterns が資料で 3種類以上の文字列に当たる / 全ブロックの 60% 超に当たらない /
aliases の呼び名が資料に 1回以上ある / doc_types の各行が 1件以上の資料に当たる / strict_kinds は「一覧表がある種類」だけ。
"""
from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

from autopilot.state import atomic_write_text
from ragkit.safe_text import regex_problem

MIN_DISTINCT = 3
MAX_COVER_RATIO = 0.60

DOMAIN_KEYS = (
    "name", "refusal_text", "cos_threshold", "doc_no_pattern", "normalize", "code_patterns", "strict_kinds",
    "name_only_kinds", "body_question_regex", "ledger_question_regex", "aliases", "alias_patterns", "doc_types",
    "default_doc_type", "system_prompt_extra", "coverage_requirements", "applicability", "max_chunk_chars",
    "header_margin", "body_font_ratio",
)


def _nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "")


def _corpus(blocks_dir) -> tuple[list[dict], dict[str, str]]:
    """(全ブロック [{doc_id, kind, text}], {doc_id: ファイル名})。ファイル名は manifest.json があればそこから。"""
    bd = Path(blocks_dir)
    files: dict[str, str] = {}
    for cand in (bd / "manifest.json", bd.parent / "manifest.json"):
        if cand.exists():
            try:
                for d in json.loads(cand.read_text(encoding="utf-8")).get("docs", []):
                    files[d["doc_id"]] = d.get("file", d["doc_id"])
            except (ValueError, KeyError):
                pass
            break
    blocks: list[dict] = []
    for p in sorted(bd.glob("*.blocks.jsonl")):
        doc_id = p.name[: -len(".blocks.jsonl")]
        files.setdefault(doc_id, doc_id)
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                b = json.loads(line)
                blocks.append({"doc_id": doc_id, "kind": b.get("kind"), "text": _nfkc(b.get("text", ""))})
    return blocks, files


def pattern_report(pattern: str, blocks: list[dict], max_examples: int = 20) -> dict:
    """{"ok","error","examples":[...異なる文字列],"distinct","cover"(当たったブロックの割合)}。"""
    problem = regex_problem(pattern)
    if problem:
        return {"ok": False, "error": problem, "examples": [], "distinct": 0, "cover": 0.0}
    rx = re.compile(pattern)
    seen: dict[str, int] = {}
    hit = 0
    for b in blocks:
        ms = [m.group(0) for m in rx.finditer(b["text"]) if m.group(0)]
        if ms:
            hit += 1
            for m in ms:
                seen[m] = seen.get(m, 0) + 1
    return {"ok": True, "error": None, "examples": list(seen)[:max_examples], "distinct": len(seen),
            "cover": (hit / len(blocks)) if blocks else 0.0}


def validate_domain(d: dict, blocks_dir, master_kinds=None) -> list[dict]:
    """落ちた項目の一覧 [{"key": "code_patterns[2]", "reason": "..."}]（空なら全部合格）。

    master_kinds: 「一覧表がある種類」の集まり。渡されたときだけ strict_kinds をそれと照らす（S7 は渡さない）。
    """
    blocks, files = _corpus(blocks_dir)
    fails: list[dict] = []
    full_text = "\n".join(b["text"] for b in blocks)

    for k in sorted(set(d) - set(DOMAIN_KEYS)):
        fails.append({"key": k, "reason": "知らない設定キー"})

    for i, cp in enumerate(d.get("code_patterns") or []):
        key = f"code_patterns[{i}]"
        if not isinstance(cp, dict) or not cp.get("pattern") or not cp.get("kind"):
            fails.append({"key": key, "reason": "kind と pattern が必要"})
            continue
        rep = pattern_report(cp["pattern"], blocks)
        if not rep["ok"]:
            fails.append({"key": key, "reason": f"正規表現が不正: {rep['error']}"})
        elif rep["distinct"] < MIN_DISTINCT:
            fails.append({"key": key, "reason": f"資料で当たる文字列が {rep['distinct']} 種類（{MIN_DISTINCT} 種類未満）"})
        elif rep["cover"] > MAX_COVER_RATIO:
            fails.append({"key": key, "reason": f"当たりすぎ（全ブロックの {rep['cover']:.0%} に当たる）"})

    for i, al in enumerate(d.get("aliases") or []):
        a = _nfkc(str(al.get("alias", ""))) if isinstance(al, dict) else ""
        if not a or a not in full_text:
            fails.append({"key": f"aliases[{i}]", "reason": f"呼び名「{a}」が資料にない"})

    for i, dt in enumerate(d.get("doc_types") or []):
        key = f"doc_types[{i}]"
        if not isinstance(dt, dict):
            fails.append({"key": key, "reason": "形が不正"})
            continue
        problems = []
        for label, pat in (("file", dt.get("file")), ("heading", dt.get("heading"))):
            problem = regex_problem(pat) if pat else None
            if problem:
                problems.append(f"{label}: {problem}")
        if problems:
            fails.append({"key": key, "reason": "正規表現が不正: " + " / ".join(problems)})
            continue
        try:
            frx = re.compile(dt["file"]) if dt.get("file") else None
            hrx = re.compile(dt["heading"]) if dt.get("heading") else None
        except re.error as e:
            fails.append({"key": key, "reason": f"正規表現が不正: {e}"})
            continue
        matched = False
        for doc_id, fname in files.items():
            if frx and not (frx.search(fname) or frx.search(doc_id)):
                continue
            if hrx and not any(hrx.search(b["text"]) for b in blocks
                               if b["doc_id"] == doc_id and b["kind"] == "heading"):
                continue
            matched = True
            break
        if not matched:
            fails.append({"key": key, "reason": "当たる資料がない"})

    declared = {cp.get("kind") for cp in d.get("code_patterns") or [] if isinstance(cp, dict)}
    for i, k in enumerate(d.get("strict_kinds") or []):
        key = f"strict_kinds[{i}]"
        if k not in declared:
            fails.append({"key": key, "reason": f"種類「{k}」の code_patterns がない"})
        elif master_kinds is not None and k not in master_kinds:
            fails.append({"key": key, "reason": f"種類「{k}」は資料に全部の一覧が無い（迷うなら入れない）"})
    return fails


def remove_items(d: dict, keys: list[str]) -> dict:
    """key（`code_patterns[2]` 形）の項目を外した写しを返す。外した種類を指す strict_kinds などの参照も外す。"""
    out = json.loads(json.dumps(d))
    drop: dict[str, set[int]] = {}
    top: set[str] = set()
    for k in keys:
        m = re.fullmatch(r"([a-z_]+)\[(\d+)\]", k or "")
        if m:
            drop.setdefault(m.group(1), set()).add(int(m.group(2)))
        elif k in out and k != "name":
            top.add(k)
    for name, idxs in drop.items():
        if isinstance(out.get(name), list):
            out[name] = [x for i, x in enumerate(out[name]) if i not in idxs]
    for k in top:
        out.pop(k, None)
    kinds = {cp.get("kind") for cp in out.get("code_patterns") or [] if isinstance(cp, dict)}
    for name in ("strict_kinds", "name_only_kinds"):
        if isinstance(out.get(name), list):
            out[name] = [k for k in out[name] if k in kinds]
    return out


def clean_domain(d: dict) -> dict:
    """知らないキーを外し、形の違うものを外す（読み込みで落ちないように）。"""
    out = {k: v for k, v in (d or {}).items() if k in DOMAIN_KEYS and v is not None}
    out.setdefault("name", "auto-domain")
    for k in ("code_patterns", "strict_kinds", "name_only_kinds", "aliases", "alias_patterns", "doc_types",
              "coverage_requirements"):
        if k in out and not isinstance(out[k], list):
            out.pop(k)
    return out


def minimal_domain(name: str = "auto-minimal") -> dict:
    """最小の設定（コードなし・種類 1つ）。統合役が 2回失敗したときに進むための設定。"""
    return {"name": name, "code_patterns": [], "strict_kinds": [], "aliases": [],
            "default_doc_type": {"type": "文書", "priority": 5}, "max_chunk_chars": 800}


def save_domain(path, d: dict) -> None:
    import yaml
    text = yaml.safe_dump(d, allow_unicode=True, sort_keys=False, default_flow_style=False)
    atomic_write_text(path, "# S2 が作ったドメイン設定（自動生成）。手で直してよい。\n" + text)


def loads_with_ragkit(path) -> None:
    """できた domain.yaml を rag-kit の読み込みで確かめる。読めなければ例外。"""
    from ragkit.domain import load_domain
    load_domain(path)
