"""チャンクを確かめる段（取り込みのあと、検索や評価の前に必ず通す）。

機械で見つけられる不具合を警告として出す。人（と Claude Code）は、警告のあとに必ずサンプルを目で読む。
警告の種類:
  too_long      表以外で上限（max_chunk_chars）の1.5倍を超える（分割が効いていない）
  too_short     30字未満（見出しだけ・ページ番号の混入など）
  empty_path    道すじが空
  page_gap      PDF のページに、チャンクが1つも無い（読めなかったページ）
  table_split   表の行が途中で終わっている（| の数が合わない行）
  no_codes_doc  コードが1つも取れなかった文書（domain の code_patterns が合っていない疑い）
"""
from __future__ import annotations

import json
import re

from .domain import Domain


def check_chunks(db, domain: Domain) -> dict:
    rows = db.execute("SELECT * FROM chunks ORDER BY id").fetchall()
    warns = []
    mx = domain.max_chunk_chars
    for r in rows:
        body = r["body"]
        n = len(body)
        if n > mx * 1.5 and not r["has_table"]:
            warns.append({"kind": "too_long", "chunk_id": r["chunk_id"], "len": n})
        if n < 30:
            warns.append({"kind": "too_short", "chunk_id": r["chunk_id"], "len": n})
        if not (r["section_path"] or "").strip():
            warns.append({"kind": "empty_path", "chunk_id": r["chunk_id"]})
        if r["has_table"]:
            lines = [ln for ln in body.splitlines() if ln.startswith("|") and not ln.startswith("|---")]
            if lines:
                widths = {ln.count("|") for ln in lines}
                if len(widths) > 1:
                    warns.append({"kind": "table_split", "chunk_id": r["chunk_id"], "widths": sorted(widths)})
    for d in db.execute("SELECT doc_id, file_name, pages FROM documents"):
        have = set()
        for r in rows:
            if r["doc_id"] == d["doc_id"]:
                have.update(range(r["page_start"], r["page_end"] + 1))
        missing = [p for p in range(1, d["pages"] + 1) if p not in have]
        if missing:
            warns.append({"kind": "page_gap", "doc": d["file_name"], "pages": missing})
        n_codes = db.execute("""SELECT COUNT(*) FROM chunk_codes cc JOIN chunks c ON c.id = cc.id
                                WHERE c.doc_id=? AND cc.kind NOT IN ('doc','alias')""", (d["doc_id"],)).fetchone()[0]
        if domain.code_patterns and n_codes == 0:
            warns.append({"kind": "no_codes_doc", "doc": d["file_name"]})
    stats = {"chunks": len(rows), "with_table": sum(1 for r in rows if r["has_table"]),
             "avg_len": round(sum(len(r["body"]) for r in rows) / max(len(rows), 1), 1),
             "max_len": max((len(r["body"]) for r in rows), default=0)}
    return {"stats": stats, "warnings": warns}


def render_report(db, domain: Domain, sample: int = 8) -> str:
    res = check_chunks(db, domain)
    lines = ["# チャンク確認", "", f"- {json.dumps(res['stats'], ensure_ascii=False)}",
             f"- 警告: {len(res['warnings'])} 件", ""]
    for w in res["warnings"]:
        lines.append(f"  - {json.dumps(w, ensure_ascii=False)}")
    lines += ["", "## サンプル（目で読む。道すじ・ページ・表・コードが正しいか）", ""]
    rows = db.execute("SELECT * FROM chunks ORDER BY id").fetchall()
    step = max(len(rows) // max(sample, 1), 1)
    for r in rows[::step][:sample]:
        codes = [c["code"] for c in json.loads(r["codes"])]
        lines += [f"### {r['chunk_id']}  p.{r['page_start']}-{r['page_end']}  [{r['doc_type']}]  {r['section_path']}",
                  f"- 長さ {len(r['body'])} / 表 {bool(r['has_table'])} / part {r['part']} / コード {codes}",
                  "```", re.sub(r"\n{2,}", "\n", r["body"])[:400], "```", ""]
    return "\n".join(lines)
