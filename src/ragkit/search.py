"""ハイブリッド検索: コード完全一致 + BM25(FTS5 trigram) + ベクトル(sqlite-vec) → RRF(k=60)。生成はしない。"""
from __future__ import annotations

import re
import sqlite3
import unicodedata

import sqlite_vec

from .domain import Domain
from .embed import get_embedder

RRF_K = 60
POOL = 20   # 各検索から RRF に入れる件数


def _alias_hits(db, domain: Domain, q: str):
    qn = domain.norm(q)
    codes, via = [], []
    for a in db.execute("SELECT alias, code FROM aliases"):
        al = domain.norm(a["alias"])
        if not al:
            continue
        if al.isdigit():   # 数字だけの呼称は、前後が数字・英字・ハイフンでないときだけ
            hit = re.search(rf"(?<![0-9A-Za-z-]){re.escape(al)}(?![0-9])", qn)
        else:
            hit = al in qn
        if hit and a["code"] not in codes:
            codes.append(a["code"])
            via.append(f"{a['alias']}→{a['code']}")
    return codes, via


def query_codes(db, domain: Domain, q: str):
    kinds = domain.extract_codes(q)
    codes = [c for c, _ in kinds]
    acodes, via = _alias_hits(db, domain, q)
    for c in acodes:
        if c not in codes:
            codes.append(c)
    return codes, via, kinds


def search_exact(db, codes):
    """並べ方: 一致したコードの数 → 見出しにあるか → 文書の優先度 → 文書順。"""
    if not codes:
        return []
    ph = ",".join("?" * len(codes))
    rows = db.execute(f"""SELECT c.id, c.heading, COALESCE(c.priority, 9) AS pr, COUNT(DISTINCT cc.code) AS n
                          FROM chunk_codes cc JOIN chunks c ON c.id = cc.id
                          WHERE cc.code IN ({ph}) GROUP BY c.id""", list(codes)).fetchall()

    def key(r):
        in_head = sum(1 for cd in codes if cd in (r["heading"] or ""))
        return (-r["n"], -in_head, r["pr"], r["id"])
    return [r["id"] for r in sorted(rows, key=key)][:POOL]


# FTS5 の演算子・引用符は、質問の断片に残さない（MATCH は常に引用符つきのリテラル）。
_FTS_DROP = re.compile("[\\s、。？?！!「」『』（）()・,.:：;/\"'`*^{}\\[\\]\\\\<>|\x00]")


def fts_query(domain: Domain, q: str) -> str:
    """trigram FTS5 用: 質問の3文字ずつの断片を OR でつなぐ（日本語は空白で単語に分かれないため）。"""
    s = _FTS_DROP.sub(" ", unicodedata.normalize("NFKC", domain.norm(q)))[:400]
    grams = []
    for piece in s.split():
        for i in range(len(piece) - 2):
            g = piece[i:i + 3]
            if g not in grams:
                grams.append(g)
            if len(grams) >= 48:
                break
        if len(grams) >= 48:
            break
    return " OR ".join('"' + g.replace('"', '""') + '"' for g in grams)


def search_bm25(db, domain: Domain, q: str):
    fq = fts_query(domain, q)
    if not fq:
        return [], {}
    try:
        rows = db.execute("SELECT rowid, bm25(chunks_fts) AS s FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY s LIMIT ?",
                          (fq, POOL)).fetchall()
    except sqlite3.OperationalError:
        return [], {}
    return [r["rowid"] for r in rows], {r["rowid"]: r["s"] for r in rows}


def search_vec(db, q: str, embedder=None):
    embedder = embedder or get_embedder()
    e = embedder.encode_query(q)
    rows = db.execute("SELECT rowid, distance FROM vec_chunks WHERE embedding MATCH ? AND k = ? ORDER BY distance",
                      (sqlite_vec.serialize_float32([float(x) for x in e]), POOL)).fetchall()
    return [r["rowid"] for r in rows], {r["rowid"]: 1 - r["distance"] for r in rows}


def chunk_to_hit(c: sqlite3.Row) -> dict:
    return {k: c[k] for k in ("chunk_id", "doc_name", "file_name", "section_path", "page_start", "page_end",
                              "heading_no", "heading", "doc_type", "body", "doc_no", "rev")}


def hybrid(db, domain: Domain, q: str, k: int = 5, embedder=None):
    codes, via_alias, kinds = query_codes(db, domain, q)
    # 文書番号は全チャンクに付くので、順位づけの完全一致からは外す（G1 の存在確認と n_exact には使う）
    docnos = {r[0] for r in db.execute("SELECT doc_no FROM documents WHERE doc_no IS NOT NULL")}
    ex_all = search_exact(db, codes)
    ex = search_exact(db, [c for c in codes if c not in docnos]) if docnos & set(codes) else ex_all
    bm, bm_s = search_bm25(db, domain, q)
    ve, ve_s = search_vec(db, q, embedder)
    score, ranks = {}, {}
    for name, lst in (("exact", ex), ("bm25", bm), ("vec", ve)):
        for r, cid in enumerate(lst, start=1):
            score[cid] = score.get(cid, 0) + 1 / (RRF_K + r)
            ranks.setdefault(cid, {})[name] = r
    top = sorted(score, key=lambda c: (-score[c], c))[:k]
    out = []
    for cid in top:
        c = db.execute("SELECT * FROM chunks WHERE id=?", (cid,)).fetchone()
        h = chunk_to_hit(c)
        h.update(rrf=round(score[cid], 5), ranks=ranks[cid],
                 bm25=round(bm_s[cid], 3) if cid in bm_s else None,
                 cos=round(ve_s[cid], 3) if cid in ve_s else None)
        out.append(h)
    info = {"codes": codes, "via_alias": via_alias, "code_kinds": kinds, "n_exact": len(ex_all),
            "top_cos": round(max(ve_s.values()), 3) if ve_s else None,
            "top_bm25": round(min(bm_s.values()), 3) if bm_s else None}
    return out, info


def get_chunk(db, chunk_id: str):
    c = db.execute("SELECT * FROM chunks WHERE chunk_id=?", (chunk_id,)).fetchone()
    return None if c is None else dict(chunk_to_hit(c), rrf=None, ranks={}, cos=None)
