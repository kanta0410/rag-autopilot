"""`ap ask`（DESIGN 4章・8.3・13章）: 1問に答える。対話は空行で終わる。

- 型（mode）は domain/runtime.yaml（load_runtime）から読む。答えの model は runtime の answer_model。
- 答えは Engine（ragkit・店）に任せる。claude は LLMPool（T03）の "answerer" 役だけで呼ぶ。
- 質問の記録は autopilot.yaml の runtime.log_questions が true のときだけ（既定は残さない）。
- 取り込み（data/rag.db）が無ければ、何もせず止まる（終了コード 2）。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from contextlib import closing
from datetime import datetime
from pathlib import Path

from autopilot.config import load_runtime
from autopilot.state import read_json
from ragkit.domain import load_domain
from ragkit.rag import Engine
from ragkit.store import connect

EXIT_OK, EXIT_BLOCKED = 0, 2
NOT_INGESTED = "まだ取り込んでいません。先に `ap quickstart` か `ap run` を実行してください。"


def _db_path(paths) -> Path:
    """S6・S8 が作った DB（.autopilot/db_pointer.json の指す先）を優先し、無ければ data/rag.db。"""
    ptr = read_json(Path(paths.ap) / "db_pointer.json", None)
    if isinstance(ptr, dict) and ptr.get("db"):
        p = Path(paths.ap) / "db_cache" / str(ptr["db"])
        if p.exists():
            return p
    return Path(paths.root) / "data" / "rag.db"


def _domain_path(paths):
    p = Path(paths.domain_dir) / "domain.yaml"
    return p if p.exists() else None


def _answer_llm(pool, model: str):
    """LLMPool の "answerer" 役を、runtime.yaml の answer_model で呼ぶ関数にする。"""
    if hasattr(pool, "models") and isinstance(pool.models, dict):
        pool.models = {**pool.models, "answerer": model}
    return pool.as_llm("answerer")


def _log_question(paths, question: str, result: dict) -> None:
    d = Path(paths.ap) / "logs"
    d.mkdir(parents=True, exist_ok=True)
    row = {"time": datetime.now().isoformat(timespec="seconds"), "question": question,
           "answer": result.get("answer"), "refused": result.get("refused"), "mode": result.get("mode")}
    with open(d / "questions.jsonl", "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _print_result(result: dict, full: bool) -> None:
    if full:
        print(json.dumps(result, ensure_ascii=False, indent=1, default=str))
        return
    if result.get("error"):
        print(f"答えを作れませんでした: {result['error']}", file=sys.stderr)
        return
    print(result.get("answer") or "資料からは判断できません。")
    cites = result.get("citations") or []
    if cites:
        print("\n出典:")
        for c in cites:
            print(f"  - {c.get('doc', '?')} p.{c.get('page', '?')}")
    if result.get("refused"):
        print("（資料に無いので断りました）")


def answer_once(ctx, question: str, mode: str, model: str, full: bool = False) -> dict:
    db = _db_path(ctx.paths)
    domain = load_domain(_domain_path(ctx.paths))
    llm = _answer_llm(ctx.llm, model)
    t0 = time.time()
    with closing(connect(str(db))) as conn:
        result = Engine(conn, domain, llm).answer(question, mode)
    result = {**result, "sec": round(time.time() - t0, 2)}
    return result


def main(ctx, argv=None) -> int:
    p = argparse.ArgumentParser(prog="ap ask", description="質問に1問答える（空の質問なら対話）")
    p.add_argument("question", nargs="*")
    p.add_argument("--quick", action="store_true", help="quickstart から呼ばれたとき（動きは同じ）")
    p.add_argument("--full", action="store_true", help="検索の経過も含めて JSON で出す")
    args = p.parse_args(list(argv or []))

    if not _db_path(ctx.paths).exists():
        print(NOT_INGESTED, file=sys.stderr)
        return EXIT_BLOCKED

    rt = load_runtime(ctx.paths)
    log_on = bool((ctx.config.get("runtime") or {}).get("log_questions", False))

    def run_one(q: str) -> None:
        result = answer_once(ctx, q, rt["mode"], rt["answer_model"], args.full)
        _print_result(result, args.full)
        if log_on:
            _log_question(ctx.paths, q, result)

    q = " ".join(args.question).strip()
    if q:
        run_one(q)
        return EXIT_OK
    # 対話: 空行で終わる
    while True:
        try:
            line = input("質問> ").strip()
        except EOFError:
            break
        if not line:
            break
        run_one(line)
    return EXIT_OK
