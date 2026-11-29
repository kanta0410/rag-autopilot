"""使い回しの鍵（DESIGN 5.1・5.3）と、評価 DB の中の置き場（answer_cache・judge_cache）。

答えの鍵 = 質問・型・答えのモデル・コード（取り込み以外）・domain.yaml・runtime.yaml・最初の検索のチャンク本文（順位つき）。
前の回でエージェントに切り替わった問は、鍵に DB 全体のハッシュを足す（2手目以降の検索は先に分からないため）。
judge の鍵 = 質問 ID・答えの文・断ったか・引用チャンクの本文・正解チャンクの本文・プロンプト・モデル。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

# 取り込み（資料 → DB）のコード。答えと判定に関わらないので鍵に入れない
INGEST_FILES = {"chunk.py", "chunk_policy.py", "extract.py", "extract_text.py", "loader.py", "store.py",
                "inspect_chunks.py", "cli.py", "__main__.py"}


def sha(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def file_hash(path) -> str:
    p = Path(path) if path else None
    if p is None or not p.is_file():
        return ""
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def code_hash(pkg_dir=None) -> str:
    """src/ragkit/ のうち取り込み以外の .py（改行を LF にそろえてから）。"""
    if pkg_dir is None:
        import ragkit
        pkg_dir = Path(ragkit.__file__).parent
    h = hashlib.sha256()
    for p in sorted(Path(pkg_dir).glob("*.py")):
        if p.name in INGEST_FILES:
            continue
        h.update(p.name.encode("utf-8"))
        h.update(p.read_bytes().replace(b"\r\n", b"\n"))
    return h.hexdigest()


def db_hash(db) -> str:
    """DB 全体: チャンク（ID と本文）・別名・コード表。"""
    h = hashlib.sha256()
    for sql in ("SELECT chunk_id, body FROM chunks ORDER BY chunk_id",
                "SELECT alias, code FROM aliases ORDER BY alias, code",
                "SELECT id, code, kind FROM chunk_codes ORDER BY id, code, kind"):
        try:
            for row in db.execute(sql):
                h.update(json.dumps(list(row), ensure_ascii=False).encode("utf-8"))
        except Exception:  # noqa: BLE001 — 表が無い DB（テスト用の小さな DB）でも動く
            continue
        h.update(b"|")
    return h.hexdigest()


def chunk_bodies(db, chunk_ids: list) -> list:
    out = []
    for cid in chunk_ids:
        r = db.execute("SELECT body FROM chunks WHERE chunk_id=?", (cid,)).fetchone()
        out.append([cid, r[0] if r else None])
    return out


def answer_key(spec: dict, mode: str, model: str, code_h: str, domain_h: str, runtime_h: str, first_hits: list) -> str:
    return sha("answer", spec.get("q"), mode, model, code_h, domain_h, runtime_h, first_hits)


def agent_key(base_key: str, db_h: str) -> str:
    return sha("agent", base_key, db_h)


def judge_key(spec: dict, answer: str, refused: bool, cited: str, gold: str, prompt_h: str, model: str) -> str:
    return sha("judge", spec.get("id"), spec.get("q"), spec.get("answer"), spec.get("keywords"), answer or "",
               bool(refused), cited, gold, prompt_h, model)


def prompt_hash() -> str:
    import judge
    return sha(judge.JUDGE_SYSTEM)


# ---- 評価 DB の中の置き場（表は evaldb.SCHEMA が作る）
def get_entry(edb, key: str):
    r = edb.execute("SELECT payload FROM answer_cache WHERE key=?", (key,)).fetchone()
    return json.loads(r[0]) if r else None


def put_entry(edb, key: str, entry: dict) -> None:
    edb.execute("INSERT OR REPLACE INTO answer_cache(key, payload) VALUES (?,?)",
                (key, json.dumps(entry, ensure_ascii=False, default=str)))
    edb.commit()


def get_judge(edb, key: str):
    r = edb.execute("SELECT payload FROM judge_cache WHERE key=?", (key,)).fetchone()
    return json.loads(r[0]) if r else None


def put_judge(edb, key: str, j: dict) -> None:
    edb.execute("INSERT OR REPLACE INTO judge_cache(key, payload) VALUES (?,?)", (key, json.dumps(j, ensure_ascii=False)))
    edb.commit()
