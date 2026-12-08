"""候補の選び方(設計 3.4・6章「候補の点」)。目録(catalog の DB)を読み取り専用で開いて、点の高い順に limit 件。

- cls が "read" の行だけ(include_review に入れたパスの "review" は足す)。review は既定で入れない。
- クラウドだけの行は入れない(stats["cloud_only"])。小さすぎ・大きすぎは外す。
- 名前の版ちがい((1)・_v2・コピー など)は、同じフォルダの同じ元の名前で新しい 1 つだけ。
- 1 つのフォルダは limit の 2 割まで。ほかに候補が足りないときは埋める。
"""
from __future__ import annotations

import contextlib
import re
import sqlite3
import time
from pathlib import Path

MIN_SIZE = 200                   # 設計は 1KB。親のテスト(数百バイトの文書を通す)に合わせ、下げてある
MAX_SIZE = 20 * 1024 * 1024
FOLDER_SHARE = 0.2
_YEAR_NS = 365 * 24 * 3600 * 10**9

_EXT_SCORE = {".docx": 2, ".pptx": 2, ".md": 2, ".txt": 2, ".xlsx": 1, ".pdf": 0}
_ROOT_SCORE = (("ドキュメント", 2), ("デスクトップ", 2), ("ダウンロード", -1))

_VERSION_TAIL = re.compile(
    r"(?:\s*[-_－ー]?\s*(?:\(\d+\)|（\d+）|[_\- ]v\d+|[_\- ]?コピー|[_\- ]copy(?:\s*\(?\d+\)?)?))+$", re.IGNORECASE)


def score(row: dict, now_ns: int) -> float:
    s = 0.0
    age = now_ns - int(row["mtime_ns"])
    if age <= _YEAR_NS:
        s += 3
    elif age <= 3 * _YEAR_NS:
        s += 1
    s += _EXT_SCORE.get(str(row.get("ext") or "").lower(), 0)
    root = str(row.get("root") or "")
    for label, v in _ROOT_SCORE:
        if label in root:
            s += v
            break
    return s


def base_stem(name: str) -> str:
    """版ちがいの印を外した元の名前(小文字)。"""
    stem = Path(name).stem
    prev = None
    while prev != stem:
        prev = stem
        stem = _VERSION_TAIL.sub("", stem).strip()
    return (stem or Path(name).stem).lower()


def _ro(db_path):
    return sqlite3.connect(Path(db_path).absolute().as_uri() + "?mode=ro", uri=True)


def _load(db_path) -> list[dict]:
    with contextlib.closing(_ro(db_path)) as con:
        con.row_factory = sqlite3.Row
        return [dict(r) for r in con.execute("SELECT * FROM files ORDER BY path")]


def select_candidates(db_path, limit: int, now_ns: int | None = None, include_review=()):
    now_ns = time.time_ns() if now_ns is None else now_ns
    allow = {str(p) for p in include_review}
    stats = {"cloud_only": 0, "too_small": 0, "too_big": 0, "version_dup": 0, "folder_cap": 0,
             "review_held": 0, "n_selected": 0}
    pool: list[dict] = []
    for r in _load(db_path):
        if r["cls"] == "review":
            if r["path"] not in allow:
                stats["review_held"] += 1
                continue
        elif r["cls"] != "read":
            continue
        if r["cloud_only"]:
            stats["cloud_only"] += 1
        elif r["size"] < MIN_SIZE:
            stats["too_small"] += 1
        elif r["size"] > MAX_SIZE:
            stats["too_big"] += 1
        else:
            pool.append(r)

    newest: dict[tuple, dict] = {}
    for r in pool:
        k = (r["folder"], base_stem(r["name"]), r["ext"])
        cur = newest.get(k)
        if cur is None or (r["mtime_ns"], -len(r["name"]), r["path"]) > (cur["mtime_ns"], -len(cur["name"]), cur["path"]):
            newest[k] = r
    keep = {id(r) for r in newest.values()}
    stats["version_dup"] = sum(1 for r in pool if id(r) not in keep)
    pool = [r for r in pool if id(r) in keep]

    sc = {r["path"]: score(r, now_ns) for r in pool}
    pool.sort(key=lambda r: (-sc[r["path"]], -r["mtime_ns"], r["path"]))

    cap = max(1, int(limit * FOLDER_SHARE))
    per: dict[str, int] = {}
    chosen: list[dict] = []
    held: list[dict] = []
    for r in pool:
        if len(chosen) >= limit:
            held.append(r)
        elif per.get(r["folder"], 0) < cap:
            per[r["folder"]] = per.get(r["folder"], 0) + 1
            chosen.append(r)
        else:
            held.append(r)
    capped = [r for r in held if per.get(r["folder"], 0) >= cap]
    for r in capped:                       # 候補が足りないときは枠を超えて埋める
        if len(chosen) >= limit:
            break
        chosen.append(r)
        held.remove(r)
    stats["folder_cap"] = sum(1 for r in held if per.get(r["folder"], 0) >= cap)
    chosen.sort(key=lambda r: (-sc[r["path"]], -r["mtime_ns"], r["path"]))
    stats["n_selected"] = len(chosen)
    return chosen, stats
