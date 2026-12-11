"""抜き出し(設計 3.2・3.5)。PC のファイルは safe_fs 経由で読み、伏せた文だけを作業フォルダに書く。

- 1 ファイルの上限: quick 4,000 字(頭 3/4 + 尻 1/4)・PDF は頭 10 ページ。
- content_secret に当たる物はファイルごと外す(何も書かない)。
- 1 ファイル timeout 秒で諦めて次へ(スレッドは捨てる)。
- 書くのは sink のメソッドだけ。texts/<tid>.txt と texts.jsonl。
"""
from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path

from . import safe_fs
from .extract_office import TooLarge, extract_office
from .redact import content_secret, redact

PDF_PAGES = 10
_OFFICE = {"docx", "pptx", "xlsx"}
_KIND = {".docx": "docx", ".pptx": "pptx", ".xlsx": "xlsx", ".md": "md", ".txt": "txt", ".pdf": "pdf"}
MIN_CHARS = 50


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp932"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    return data.decode("utf-8", errors="replace")


def _pdf_text(f) -> tuple[str, int]:
    import pdfplumber
    with pdfplumber.open(f) as pdf:
        pages = pdf.pages[:PDF_PAGES]
        return "\n".join((p.extract_text() or "") for p in pages), len(pages)


def shape(text: str, max_chars: int) -> str:
    """上限を超えたら、頭 3/4 + 尻 1/4(4,000 字なら 3,000 + 1,000)。"""
    if len(text) <= max_chars:
        return text
    head = max_chars * 3 // 4
    return text[:head] + text[len(text) - (max_chars - head):]


def extract_text(path, kind: str, max_chars: int) -> dict:
    """{"text"(頭+尻に詰めた・伏せる前), "author", "sha256", "pages", "secret", "n_chars"}。"""
    author = None
    pages = None
    with safe_fs.open_ro(path) as f:
        data = f.read()
        sha = hashlib.sha256(data).hexdigest()
        if kind == "pdf":
            f.seek(0)
            text, pages = _pdf_text(f)
    if kind in _OFFICE:
        r = extract_office(path)
        text, author = r["text"], r["author"]
    elif kind != "pdf":
        text = _decode(data)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return {"text": shape(text, max_chars), "author": author, "sha256": sha, "pages": pages,
            "secret": content_secret(text), "n_chars": len(text.strip())}


def _work(row: dict, max_chars: int) -> dict:
    """1 件の処理(スレッドの中)。理由つきで返す。"""
    path = row["path"]
    kind = _KIND.get(str(row.get("ext") or "").lower())
    if kind is None:
        return {"skip": "unsupported"}
    try:
        r = extract_text(path, kind, max_chars)
    except safe_fs.CloudOnly:
        return {"skip": "cloud_only"}
    except TooLarge:
        return {"skip": "too_large"}
    except Exception:
        return {"skip": "unreadable"}
    if r.get("secret"):
        return {"skip": "secret_content"}
    if r.get("n_chars", len(r["text"].strip())) < MIN_CHARS:
        return {"skip": "too_short"}
    text, red = redact(r["text"])
    return {"text": text[:max_chars], "red": red, "author": r["author"], "sha256": r["sha256"], "kind": kind}


def run_extract(sink, work_root, rows, max_chars: int = 4000, workers: int = 4, timeout: float = 30) -> dict:
    work_root = Path(work_root)
    skipped: dict[str, int] = {}
    redactions: dict[str, int] = {}
    index: list[dict] = []
    seen: set[str] = set()
    chars_total = 0

    def skip(why: str):
        skipped[why] = skipped.get(why, 0) + 1

    ex = ThreadPoolExecutor(max_workers=max(1, workers))
    try:
        futs = [(row, ex.submit(_work, row, max_chars)) for row in rows]
        for row, fut in futs:
            try:
                res = fut.result(timeout=timeout)
            except FutureTimeout:
                fut.cancel()
                skip("timeout")
                continue
            except Exception:
                skip("unreadable")
                continue
            if "skip" in res:
                skip(res["skip"])
                continue
            if res["sha256"] in seen:
                skip("duplicate")
                continue
            seen.add(res["sha256"])
            tid = f"t{len(index) + 1:04d}"
            sink.write_text(work_root / "texts" / f"{tid}.txt", res["text"])
            for k, n in res["red"].items():
                redactions[k] = redactions.get(k, 0) + n
            chars_total += len(res["text"])
            index.append({"tid": tid, "path": row["path"], "kind": res["kind"], "mtime_ns": row["mtime_ns"],
                          "size": row["size"], "sha256": res["sha256"], "author": res["author"],
                          "chars": len(res["text"]), "redactions": sum(res["red"].values())})
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    sink.write_text(work_root / "texts.jsonl",
                    "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in index))
    return {"n_ok": len(index), "skipped": skipped, "redactions": redactions, "chars_total": chars_total}
