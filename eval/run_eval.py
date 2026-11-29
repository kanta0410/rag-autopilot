"""質問セットを流して eval.db に記録し、REPORT.md を作る。

  python eval/run_eval.py                       # eval/questions.jsonl（無ければ questions.example.jsonl）を adaptive で
  python eval/run_eval.py --modes normal,adaptive --llm claude-cli --model haiku
  python eval/run_eval.py --split dev           # dev だけ
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "src", ROOT / "eval"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from evaldb import connect, finish_run, save_extra, save_judgement, save_result, start_run  # noqa: E402
from judge import judge as run_judge  # noqa: E402
from phases import ingest_stats, retrieval_ranks  # noqa: E402
from report import build_report  # noqa: E402
from scoring import gold_integrity, has_quote, question_point, resolve_gold, score_row  # noqa: E402


def load_questions(path: Path, split: str = "all") -> list:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            q = json.loads(line)
            q.setdefault("split", "dev")
            if split == "all" or q["split"] == split:
                rows.append(q)
    return rows


def run_mode(engine, questions: list, mode: str, edb, meta: dict | None = None, log=print,
             judge_llm=None, judge_model: str = "", repeats: int = 1, quarantine_ids=()) -> int:
    """judge_llm: llm(system, prompt) 形式の関数。None なら LLM 判定をしない。"""
    meta = dict(meta or {})
    try:
        meta["ingest"] = ingest_stats(engine)
    except Exception:  # noqa: BLE001 — 取り込み統計が取れなくても評価は回す
        pass
    if judge_llm is not None:
        meta["judge"] = judge_model
    run_id = start_run(edb, mode, meta)
    quarantine_ids = set(quarantine_ids)
    for spec, rep in [(q, r) for q in questions if q["id"] not in quarantine_ids for r in range(max(1, repeats))]:
        t0 = time.time()
        try:
            r = engine.answer(spec["q"], mode=mode)
        except Exception as e:  # noqa: BLE001 — 1問の失敗で全体を止めない
            r = {"answer": None, "error": f"{type(e).__name__}: {e}", "trace": [], "sec": round(time.time() - t0, 3)}
        gold_sets = resolve_gold(engine.db, spec.get("gold") or [])
        m = score_row(r, spec, gold_sets)
        rid = save_result(edb, run_id, spec, r, m)
        try:
            rk_first, rk_all = retrieval_ranks(engine, spec["q"], gold_sets)
        except Exception:  # noqa: BLE001
            rk_first = rk_all = None
        jv = ""
        j = None
        if judge_llm is not None:
            j = run_judge(judge_llm, spec, r, engine.db, gold_sets)
            save_judgement(edb, rid, j, judge_model)
            jv = f" judge={j['verdict']}"
        gold = spec.get("gold") or []
        save_extra(edb, rid, expect_refuse=int(bool(spec.get("expect_refuse"))), kw_ok=int(bool(m["keywords_ok"])),
                   rank_first=rk_first, rank_all=rk_all, repeat=rep,
                   integrity=gold_integrity(engine.db, gold) if has_quote(gold) else None,
                   score=question_point(spec, r, j) if j is not None else None)
        log(f"[{mode}] {spec['id']} correct={m['correct']} agent={r.get('agent_used')} tools={r.get('tool_calls')}{jv}")
    finish_run(edb, run_id)
    return run_id


def default_questions() -> Path:
    mine = ROOT / "eval" / "questions.jsonl"
    return mine if mine.exists() else ROOT / "eval" / "questions.example.jsonl"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--questions", default=None)
    ap.add_argument("--db", default="data/rag.db")
    ap.add_argument("--eval-db", default="data/eval.db")
    ap.add_argument("--domain", default=None)
    ap.add_argument("--modes", default="adaptive")
    ap.add_argument("--split", choices=("all", "dev", "heldout"), default="all")
    ap.add_argument("--llm", choices=("claude-cli", "extractive"), default="claude-cli")
    ap.add_argument("--model", default="haiku")
    ap.add_argument("--judge", default="none", help="LLM 判定のモデル（sonnet など）。none なら判定しない")
    ap.add_argument("--repeats", type=int, default=1, help="同じ問を何回答えるか")
    ap.add_argument("--quarantine", default=None, help="隔離した問の一覧（JSONL）。載っている ID は答えない")
    ap.add_argument("--report", default="eval/REPORT.md")
    ap.add_argument("--summary", default="eval/last_summary.json")
    ap.add_argument("--with-heldout", action="store_true", help="人が見る用。REPORT.md に held-out の率を載せる")
    a = ap.parse_args(argv)

    from ragkit.llm import get_llm
    from ragkit.rag import Engine
    engine = Engine.open(a.db, a.domain, get_llm(a.llm, a.model))
    qpath = Path(a.questions) if a.questions else default_questions()
    questions = load_questions(qpath, a.split)
    edb = connect(a.eval_db)
    judge_llm = None if a.judge.lower() == "none" else get_llm("claude-cli", a.judge)
    meta = {"questions": qpath.name, "n": len(questions), "llm": a.llm, "model": a.model, "split": a.split}
    qids = set()
    if a.quarantine and Path(a.quarantine).exists():
        qids = {json.loads(x)["id"] for x in Path(a.quarantine).read_text(encoding="utf-8").splitlines() if x.strip()}
    for mode in a.modes.split(","):
        run_mode(engine, questions, mode.strip(), edb, meta, judge_llm=judge_llm, judge_model=a.judge,
                 repeats=a.repeats, quarantine_ids=qids)
    edb.close()
    primary = "adaptive" if "adaptive" in a.modes else a.modes.split(",")[0].strip()
    s = build_report(a.eval_db, a.report, a.summary, primary, a.with_heldout)
    from phase_dashboard import build_dashboard
    build_dashboard(a.eval_db, str(ROOT / "eval" / "phase_dashboard.html"))
    print(json.dumps({m: {"correct_rate": v.get("correct_rate"), "switch_rate": v.get("switch_rate")} for m, v in s["modes"].items()}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
