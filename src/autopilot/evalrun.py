"""評価 v2（DESIGN 5章・13章）。dev か held-out を R 回ずつ答えて採点し、評価 DB に書く。

- 答えの使い回し: 鍵（eval/cache.py）が前と同じ問は、前の答えをそのまま使う。変わった問だけ答え直す。
- 採点は毎回やり直す（写しの解決・順位・integrity・ルール採点。LLM なし）。judge は 5.1 の鍵で使い回す。
- 隔離した問（eval/quarantine.jsonl）は答えず、点は「除いた点」と「0点として分母に残した点」の両方を返す。
- calls = engine.answer を実際に呼んだ回数 + judge を実際に呼んだ回数。
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
from pathlib import Path

_EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"
if str(_EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(_EVAL_DIR))

import cache  # noqa: E402
import evaldb  # noqa: E402
import judge as judge_mod  # noqa: E402
import noise  # noqa: E402
from phases import gold_ranks, ingest_stats, phase_scores, search_ids  # noqa: E402
from scoring import gold_integrity, has_quote, question_point, resolve_gold, score_row  # noqa: E402

from autopilot import config as apconfig  # noqa: E402


def load_jsonl(path) -> list:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")]


def load_quarantine_ids(paths) -> set:
    return {r["id"] for r in load_jsonl(Path(paths.eval_dir) / "quarantine.jsonl") if r.get("id")}


def _load_questions(paths, split: str) -> list:
    if split == "heldout":
        from autopilot import vault
        rows = vault.load_heldout("evalrun")
    else:
        rows = load_jsonl(Path(paths.eval_dir) / "questions.dev.jsonl")
    return [{**r, "split": split} for r in rows]


def default_edb_path(paths, split: str) -> Path:
    """dev は .autopilot/eval_dev.db・held-out は保管庫の eval_heldout.db（別のパス）。"""
    if split == "heldout":
        from autopilot import vault
        return vault.active_vault() / "eval_heldout.db"
    return Path(paths.ap) / "eval_dev.db"


def _domain_file(paths, domain_path=None) -> Path:
    if domain_path:
        return Path(domain_path)
    mine = Path(paths.domain_dir) / "domain.yaml"
    if mine.exists():
        return mine
    env = os.environ.get("RAGKIT_DOMAIN")
    return Path(env) if env else Path(paths.domain_dir) / "example.yaml"


def _open_engine(ctx, db_path, domain_path):
    from ragkit.rag import Engine
    dbp = db_path or (Path(ctx.paths.root) / "data" / "rag.db")
    return Engine.open(str(dbp), str(_domain_file(ctx.paths, domain_path)), ctx.llm.as_llm("answerer"))


def _strip(res: dict) -> dict:
    return {k: v for k, v in res.items() if k != "trace"}


def _ask(engine, spec: dict, mode: str) -> dict:
    try:
        return engine.answer(spec["q"], mode=mode)
    except Exception as e:  # noqa: BLE001 — 1問の失敗で全体を止めない
        return {"answer": None, "error": f"{type(e).__name__}: {e}", "trace": []}


def evaluate(ctx, split: str, repeats: int, mode: str | None = None, only_changed: bool = True, *,
             engine=None, questions: list | None = None, edb_path=None, judge_llm=None, db_path=None,
             domain_path=None, quarantine_ids=None) -> dict:
    """返す: {"score","n","per_question":{id:[点...]},"phases":{...},"calls","changed_ids":[...], ...}

    score = 隔離を除いた点 / score_quarantine_zero = 隔離を 0点として分母に残した点 / band = 今回の揺れの幅。
    engine・questions・edb_path などの引数は、テストと呼び出し側（S6・S7）が差し込むため。
    """
    paths = ctx.paths
    rt = apconfig.load_runtime(paths)
    mode = mode or rt["mode"]
    answer_model = rt["answer_model"]
    cfg = ctx.config or {}
    judge_model = (cfg.get("models") or {}).get("judge", "sonnet")
    floor_q = (cfg.get("eval") or {}).get("band_floor_questions", 2)
    if split not in ("dev", "heldout"):
        raise ValueError("split は dev か heldout")
    own_engine = engine is None
    if own_engine:
        engine = _open_engine(ctx, db_path, domain_path)
    if judge_llm is None:
        judge_llm = ctx.llm.as_llm("judge")
    qs = questions if questions is not None else _load_questions(paths, split)
    qs = [{**q, "split": split} for q in qs]
    qids = load_quarantine_ids(paths) if quarantine_ids is None else set(quarantine_ids)
    quarantined = [q["id"] for q in qs if q["id"] in qids]
    active = [q for q in qs if q["id"] not in qids]

    code_h = cache.code_hash()
    domain_h = cache.file_hash(_domain_file(paths, domain_path))
    runtime_h = cache.file_hash(paths.runtime_file)
    prompt_h = cache.prompt_hash()
    db = engine.db
    db_h_box: list = []

    def db_h() -> str:
        if not db_h_box:
            db_h_box.append(cache.db_hash(db))
        return db_h_box[0]

    answer_calls = judge_calls = errors = 0
    changed: list = []
    per_question: dict = {}
    edb_file = Path(edb_path) if edb_path else default_edb_path(paths, split)
    try:
        with contextlib.closing(evaldb.connect(edb_file)) as edb:
            meta = {"split": split, "n": len(active), "repeats": repeats, "answer_model": answer_model,
                    "quarantined": len(quarantined)}
            try:
                meta["ingest"] = ingest_stats(engine)
            except Exception:  # noqa: BLE001 — 取り込み統計が取れなくても評価は回す
                pass
            run_id = evaldb.start_run(edb, mode, meta)
            for spec in active:
                top_ids = search_ids(engine, spec["q"])
                first_hits = cache.chunk_bodies(db, top_ids[:5])
                base = cache.answer_key(spec, mode, answer_model, code_h, domain_h, runtime_h, first_hits)
                cached: list = []
                if only_changed:
                    m = cache.get_entry(edb, base)
                    if m is not None:
                        ent = cache.get_entry(edb, cache.agent_key(base, db_h())) if m.get("agent_used") else m
                        cached = list((ent or {}).get("answers") or [])
                answers = cached[:repeats]
                need = repeats - len(answers)
                if need > 0:
                    changed.append(spec["id"])
                for _ in range(max(0, need)):
                    answer_calls += 1
                    answers.append(_strip(_ask(engine, spec, mode)))
                if need > 0 and not any(a.get("error") for a in answers):
                    if any(a.get("agent_used") for a in answers):
                        # エージェントに切り替わった問: 印だけ置き、答えは DB 全体のハッシュつきの鍵に置く
                        cache.put_entry(edb, base, {"agent_used": True, "answers": []})
                        cache.put_entry(edb, cache.agent_key(base, db_h()), {"agent_used": True, "answers": answers})
                    else:
                        cache.put_entry(edb, base, {"agent_used": False, "answers": answers})
                gold = spec.get("gold") or []
                gold_sets = resolve_gold(db, gold)            # 採点は毎回やり直す
                integrity = gold_integrity(db, gold) if has_quote(gold) else None
                rk_first, rk_all = gold_ranks(top_ids, gold_sets)
                points = []
                for i, res in enumerate(answers):
                    res = {**res, "search_top10": top_ids, "gold_ids": [sorted(g) for g in gold_sets]}
                    m = score_row(res, spec, gold_sets)
                    jd = None
                    if (not spec.get("expect_refuse") and not res.get("error") and res.get("answer") is not None
                            and not res.get("refused")):
                        jk = cache.judge_key(spec, res.get("answer"), res.get("refused"), judge_mod.cited_text(db, res),
                                             judge_mod.gold_text(db, gold_sets), prompt_h, judge_model)
                        jd = cache.get_judge(edb, jk)
                        if jd is None:
                            jd = judge_mod.judge(judge_llm, spec, res, db, gold_sets)
                            judge_calls += 1
                            if jd.get("verdict") != "error":
                                cache.put_judge(edb, jk, jd)
                    pt = question_point(spec, res, jd)
                    if res.get("error") or (jd and jd.get("verdict") == "error"):
                        errors += 1
                    points.append(pt)
                    rid = evaldb.save_result(edb, run_id, spec, res, m)
                    evaldb.save_extra(edb, rid, expect_refuse=int(bool(spec.get("expect_refuse"))),
                                      kw_ok=int(bool(m["keywords_ok"])), rank_first=rk_first, rank_all=rk_all,
                                      repeat=i, input_key=base, integrity=integrity, score=pt)
                    if jd:
                        evaldb.save_judgement(edb, rid, jd, judge_model)
                per_question[spec["id"]] = points
            evaldb.finish_run(edb, run_id)
            phases = phase_scores(edb, run_id, split)
    finally:
        if own_engine:
            with contextlib.suppress(Exception):
                engine.db.close()

    n = len(per_question)
    means = [sum(v) / len(v) for v in per_question.values() if v]
    score = sum(means) / n if n else 0.0
    nq = len(quarantined)
    zero = (sum(means) / (n + nq)) if (n + nq) else 0.0
    full = bool(n) and len(changed) == n
    return {"score": score, "n": n, "per_question": per_question, "phases": phases,
            "calls": answer_calls + judge_calls, "answer_calls": answer_calls, "judge_calls": judge_calls,
            "changed_ids": changed, "run_id": run_id, "score_quarantine_zero": zero, "n_quarantined": nq,
            "quarantined_ids": quarantined, "band": noise.band(per_question, repeats, floor_q, full_reeval=full),
            "errors": errors, "error_rate": errors / max(1, n * repeats), "mode": mode, "edb_path": str(edb_file)}
