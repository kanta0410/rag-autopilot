"""pc-ask(設計 5章): 作った KB に質問する。1 枚 = 1 チャンク・芯は system_prompt_extra。

- 作業フォルダ(work_root)の ingest/<id>.md を ragkit の ingest で data/rag.db に取り込む。
- 書くのは sink 経由だけ。DB は ragkit が作業フォルダの中に作る。
"""
from __future__ import annotations

import json
import os
import sys
from contextlib import closing, contextmanager
from pathlib import Path

import yaml

from ragkit.domain import load_domain
from ragkit.rag import Engine
from ragkit.store import connect, ingest

from .sink import Sink

REFUSAL = "KB からは分かりません。"
EXTRA_HEAD = "あなたはこの人の KB だけで答える。"
NO_KB = "まだ KB がありません。先に pc-build を実行してください。"
EXIT_OK, EXIT_BLOCKED = 0, 2


CHUNKING = {"version": 1, "name": "pc-one-card", "default": {
    "unit": "fixed", "max_chars": 2000, "overlap_sentences": 0, "path_prefix": False}}


@contextmanager
def _chunking_env(path):
    """ragkit は切り方を環境変数 RAGKIT_CHUNKING から読む。取り込みの間だけ、1 枚 = 1 チャンクの方針に向ける。"""
    old = os.environ.get("RAGKIT_CHUNKING")
    os.environ["RAGKIT_CHUNKING"] = str(path)
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("RAGKIT_CHUNKING", None)
        else:
            os.environ["RAGKIT_CHUNKING"] = old


def _db(work_root) -> Path:
    return Path(work_root) / "data" / "rag.db"


def prepare_ask(sink, work_root, kb_root, core_text: str, cards: list[dict]) -> Path:
    """domain.yaml・DB・cardmap.json を作業フォルダに作る。返すのは DB のパス。"""
    work = Path(work_root)
    dom = {
        "name": "my-kb", "refusal_text": REFUSAL, "cos_threshold": 0.0, "max_chunk_chars": 2000,
        "system_prompt_extra": EXTRA_HEAD + "\n" + str(core_text or ""),
    }
    dom_path = sink.write_text(work / "domain" / "domain.yaml",
                               yaml.safe_dump(dom, allow_unicode=True, sort_keys=False))
    chunk_path = sink.write_text(work / "domain" / "chunking.yaml", yaml.safe_dump(CHUNKING, sort_keys=False))
    db = sink.path(_db(work))
    sink.mkdir(db.parent)
    if sink.exists(db):
        sink.remove(db)
    with _chunking_env(chunk_path):
        ingest(str(sink.path(work / "ingest")), load_domain(dom_path), str(db))
    cmap = {}
    for c in cards:
        cid = str(c.get("id") or "")
        cmap[f"{cid}.md"] = {"id": cid, "source": c.get("source", ""), "title": c.get("title", "")}
    sink.write_text(work / "cardmap.json", json.dumps(cmap, ensure_ascii=False, indent=1))
    return db


def _cards_from(conn, cmap: dict, citations: list) -> list[dict]:
    out, seen = [], set()
    for ct in citations or []:
        cid = ct.get("chunk_id") if isinstance(ct, dict) else None
        if not cid:
            continue
        row = conn.execute("select file_name from chunks where chunk_id=?", (cid,)).fetchone()
        info = cmap.get(row[0]) if row else None
        if info and info["id"] not in seen:
            seen.add(info["id"])
            out.append({"id": info["id"], "source": info["source"]})
    return out


def ask(work_root, question: str, llm) -> dict:
    """1 問に答える。返す dict に cards: [{id, source}] を足す。"""
    work = Path(work_root)
    sink = Sink(work)
    domain = load_domain(sink.path(work / "domain" / "domain.yaml"))
    cmap = json.loads(sink.read_text(work / "cardmap.json", default="{}") or "{}")
    with closing(connect(str(sink.path(_db(work))))) as conn:
        result = Engine(conn, domain, llm.as_llm("answerer")).answer(question, "normal")
        cards = _cards_from(conn, cmap, result.get("citations"))
    return {**result, "cards": cards}


def print_answer(result: dict) -> None:
    if result.get("error"):
        print(f"答えを作れませんでした: {result['error']}", file=sys.stderr)
        return
    print(result.get("answer") or REFUSAL)
    cards = result.get("cards") or []
    if cards:
        print("\n出典:")
        for c in cards:
            print(f"  - {c.get('id')}  {c.get('source', '')}")
    if result.get("refused"):
        print("（KB に無いので断りました）")


def main(work_root, argv, llm) -> int:
    """`ap pc-ask ["質問"]`。質問なしなら対話(空行で終わる)。"""
    work = Path(work_root)
    if not Sink(work).exists(_db(work)):
        print(NO_KB, file=sys.stderr)
        return EXIT_BLOCKED
    q = " ".join(argv or []).strip()
    if q:
        print_answer(ask(work, q, llm))
        return EXIT_OK
    while True:
        try:
            line = input("質問> ").strip()
        except EOFError:
            break
        if not line:
            break
        print_answer(ask(work, line, llm))
    return EXIT_OK
