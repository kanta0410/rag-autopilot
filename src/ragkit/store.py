"""SQLite に保存: chunks・FTS5(trigram)・sqlite-vec・コード表・別名表。ingest 全体もここ。

ingest は DB を毎回作り直す（差分更新はしない。READINESS.md の「更新時の再取り込み」を参照）。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from pathlib import Path

import sqlite_vec

from .chunk import build_chunks, parse_doc_no, slug_doc_id
from .domain import Domain
from .embed import get_embedder
from .loader import extract_any, list_docs

DEFAULT_DB = os.environ.get("RAGKIT_DB", "data/rag.db")

SCHEMA = """
CREATE TABLE documents(doc_id TEXT PRIMARY KEY, file_name TEXT, title TEXT, doc_no TEXT, rev TEXT, pages INT, sha256 TEXT);
CREATE TABLE chunks(id INTEGER PRIMARY KEY, chunk_id TEXT UNIQUE, doc_id TEXT, doc_name TEXT, file_name TEXT,
  doc_no TEXT, rev TEXT, page_start INT, page_end INT, chapter TEXT, heading_no TEXT, heading TEXT, section_path TEXT,
  doc_type TEXT, priority INT, primary_code TEXT, codes TEXT, has_table INT, part TEXT, body TEXT, search_text TEXT);
CREATE TABLE chunk_codes(id INT, code TEXT, kind TEXT);
CREATE INDEX ix_codes ON chunk_codes(code);
CREATE TABLE aliases(alias TEXT, code TEXT, source TEXT);
CREATE VIRTUAL TABLE chunks_fts USING fts5(search_text, tokenize='trigram');
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
"""


def connect(path: str | None = None) -> sqlite3.Connection:
    db = sqlite3.connect(path or DEFAULT_DB)
    db.enable_load_extension(True)
    sqlite_vec.load(db)
    db.row_factory = sqlite3.Row
    return db


def collect_aliases(domain: Domain, chunks) -> list:
    out = [{"alias": a["alias"], "code": a["code"], "source": "domain"} for a in domain.aliases]
    for c in chunks:
        for ap in domain.alias_patterns:
            for m in re.finditer(ap["pattern"], domain.norm(c.body)):
                al, cd = m.group(ap.get("alias_group", 1)), m.group(ap.get("code_group", 2))
                if al and cd:
                    out.append({"alias": al.strip(), "code": cd.strip(), "source": f"{c.doc_id} p{c.page_start}"})
    seen, res = set(), []
    for a in out:
        k = (a["alias"], a["code"])
        if k not in seen:
            seen.add(k)
            res.append(a)
    return res


def add_alias_codes(chunks, aliases, min_len: int = 2) -> None:
    """別名（現場呼称）を本文に含むチャンクに、正式コードを kind=alias で足す。"""
    for c in chunks:
        have = {x["code"] for x in c.codes}
        for a in aliases:
            if len(a["alias"]) >= min_len and a["alias"] in c.body and a["code"] not in have:
                c.codes.append({"code": a["code"], "kind": "alias"})
                have.add(a["code"])


def build_db(out: str, documents: list, chunks: list, aliases: list, embedder=None, domain: Domain | None = None) -> None:
    embedder = embedder or get_embedder()
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    if os.path.exists(out):
        os.remove(out)
    db = connect(out)
    db.executescript(SCHEMA)
    for d in documents:
        db.execute("INSERT INTO documents VALUES(?,?,?,?,?,?,?)",
                   (d["doc_id"], d["file_name"], d["title"], d["doc_no"], d["rev"], d["pages"], d["sha256"]))
    for i, c in enumerate(chunks, start=1):
        db.execute("INSERT INTO chunks VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            i, c.chunk_id, c.doc_id, c.doc_name, c.file_name, c.doc_no, c.rev, c.page_start, c.page_end,
            c.chapter, c.heading_no, c.heading, c.section_path, c.doc_type, c.priority, c.primary_code,
            json.dumps(c.codes, ensure_ascii=False), int(c.has_table), c.part, c.body, c.search_text))
        for cd in c.codes:
            db.execute("INSERT INTO chunk_codes VALUES(?,?,?)", (i, cd["code"], cd["kind"]))
        db.execute("INSERT INTO chunks_fts(rowid, search_text) VALUES(?,?)", (i, (domain.norm(c.search_text) if domain else _fts_norm(c.search_text))))
    for a in aliases:
        db.execute("INSERT INTO aliases VALUES(?,?,?)", (a["alias"], a["code"], a["source"]))
    if chunks:
        embs = embedder.encode_docs([c.search_text for c in chunks])
        dim = int(embs.shape[1])
    else:
        embs, dim = [], embedder.dim
    dim = int(dim)
    if not 1 <= dim <= 4096:
        raise ValueError("埋め込みの次元が不正です")
    db.execute(f"CREATE VIRTUAL TABLE vec_chunks USING vec0(embedding float[{dim}] distance_metric=cosine)")
    for i, e in enumerate(embs, start=1):
        db.execute("INSERT INTO vec_chunks(rowid, embedding) VALUES(?,?)", (i, sqlite_vec.serialize_float32([float(x) for x in e])))
    db.executemany("INSERT INTO meta VALUES(?,?)", [("embedder", embedder.name), ("dim", str(dim))])
    db.commit()
    db.close()


def _fts_norm(s: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFKC", s)


def ingest(pdf_dir: str, domain: Domain, out: str | None = None, embedder=None, chunks_out: str | None = None,
           deny_globs: list | None = None) -> dict:
    """資料のフォルダ（PDF・Markdown・テキスト）を取り込む。引数名 pdf_dir は古い呼び出しのため残す。

    返す dict の `corpus_sha256` は documents.sha256（元のバイトのハッシュ）から作る。DB の名前の元になる。
    秘密らしい名前のファイルは開かず `excluded` に、読めない資料は `skipped` に出す。
    """
    paths, excluded = list_docs(pdf_dir, deny_globs)
    if not paths:
        raise FileNotFoundError(f"資料（PDF・Markdown・テキスト）が見つかりません: {pdf_dir}")
    documents, chunks, taken, skipped = [], [], set(), []
    for p in paths:
        try:
            doc = extract_any(p, domain, root=pdf_dir)
        except Exception as e:  # noqa: BLE001  1件の失敗は記録して次へ
            skipped.append({"file": p.name, "reason": f"{type(e).__name__}: {e}"})
            continue
        doc_id = slug_doc_id(doc.file_name, taken)
        doc_no, rev = parse_doc_no(domain, doc.first_page_text)
        cs = build_chunks(doc, domain, doc_id, doc_no, rev)
        documents.append({"doc_id": doc_id, "file_name": doc.file_name, "title": doc.title, "doc_no": doc_no,
                          "rev": rev, "pages": doc.n_pages, "sha256": doc.sha256})
        chunks.extend(cs)
    if not documents:
        raise FileNotFoundError(f"読める資料がありません（{len(skipped)} 件が非対応・壊れ）: {pdf_dir}")
    aliases = collect_aliases(domain, chunks)
    add_alias_codes(chunks, aliases)
    out = out or DEFAULT_DB
    build_db(out, documents, chunks, aliases, embedder, domain)
    if chunks_out:
        Path(chunks_out).parent.mkdir(parents=True, exist_ok=True)
        with open(chunks_out, "w", encoding="utf-8", newline="\n") as f:
            for c in chunks:
                f.write(json.dumps(c.__dict__, ensure_ascii=False) + "\n")
    h = hashlib.sha256()
    for d in sorted(documents, key=lambda d: d["file_name"]):
        h.update(f"{d['file_name']}\x00{d['sha256']}\x00".encode("utf-8"))
    return {"documents": len(documents), "chunks": len(chunks), "aliases": len(aliases), "db": out,
            "corpus_sha256": h.hexdigest(), "excluded": [p.name for p in excluded], "skipped": skipped}
