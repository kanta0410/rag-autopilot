"""S5 型選び（DESIGN 4章 S5）。通常 / エージェント / 切り替え を、数字だけで決める（LLM に選ばせない）。

やること:
 (1) dev 全問を normal で 1回
 (2) 「難しい組」= normal で満点でなかった問 + 検索で根拠が 5位以内にそろわない問 + 複合・文書またぎの問 を agent で 1回
 (3) normal で満点だった問から 10問を（種を固定して）抜き、agent で 1回（壊れる数を見る）
 (4) dev 全問を adaptive で 1回 → 切り替えの適合率・再現率
決め方（上から順）:
 ① normal の点 >= 0.90 かつ エージェントの純増（直った問 − 壊れた問）< 2 → normal
 ② 純増 >= 2 かつ 切り替えの再現率 >= 0.60 → adaptive
 ③ 純増 >= 2 かつ 再現率 < 0.60 かつ 1問あたりの呼び出しが上限以内 → agent
 ④ どれでもない → adaptive（差なし）
出力: domain/runtime.yaml（config.save_runtime で書く）・.autopilot/mode_decision.json（数字の全部と当てはまった行）。
評価が落ちたら adaptive のまま進み、mode_decision.json に「未測定」と書く。質問文は書かない。
"""
from __future__ import annotations

import random
from pathlib import Path

from autopilot import chunk_select, evalrun
from autopilot import config as apconfig
from autopilot.stages import Ctx, StageResult
from autopilot.state import atomic_write_json, read_json

NORMAL_OK = 0.90
NET_MIN = 2
RECALL_MIN = 0.60
SAMPLE_N = 10
COMPLEX_TYPES = ("composite", "cross_doc")
LABELS = {1: "normal", 2: "adaptive", 3: "agent", 4: "adaptive（差なし）"}

_evaluate = evalrun.evaluate          # テストが差し替える


def decide(normal_score: float, net_gain: int, switch_recall, calls_per_question: float, max_calls: float,
           recall_min: float = RECALL_MIN) -> dict:
    """DESIGN S5 の表。返す: {"row","label","mode","reason"}。"""
    RECALL_MIN = recall_min  # noqa: N806
    if normal_score >= NORMAL_OK and net_gain < NET_MIN:
        return _d(1, f"normal の点 {normal_score:.2f} >= {NORMAL_OK} かつ エージェントの純増 {net_gain} < {NET_MIN}")
    if net_gain >= NET_MIN and switch_recall is not None and switch_recall >= RECALL_MIN:
        return _d(2, f"純増 {net_gain} >= {NET_MIN} かつ 切り替えの再現率 {switch_recall:.2f} >= {RECALL_MIN}")
    if net_gain >= NET_MIN and calls_per_question <= max_calls:
        rec = "未測定" if switch_recall is None else f"{switch_recall:.2f}"
        return _d(3, f"純増 {net_gain} >= {NET_MIN}・再現率 {rec} < {RECALL_MIN}・1問あたり {calls_per_question:.1f} 回 <= 上限 {max_calls}")
    why = "差が出なかった"
    if net_gain >= NET_MIN:
        why = f"純増 {net_gain} はあるが、再現率が足りず 1問あたり {calls_per_question:.1f} 回が上限 {max_calls} を超える"
    return _d(4, why)


def _d(row: int, reason: str) -> dict:
    label = LABELS[row]
    return {"row": row, "label": label, "mode": "normal" if row == 1 else "agent" if row == 3 else "adaptive",
            "reason": reason}


# ------------------------------------------------------------------ 部品
def _resolve_db(ctx: Ctx) -> Path:
    """S4 が選んだ DB。無ければ今の chunking.yaml で取り込む。"""
    sel = read_json(Path(ctx.paths.ap) / "chunk_select.json", {}) or {}
    if sel.get("db") and Path(sel["db"]).exists():
        return Path(sel["db"])
    from ragkit.chunk_policy import default_policy
    from ragkit.safe_text import load_yaml
    cy = Path(ctx.paths.domain_dir) / "chunking.yaml"
    pol = (load_yaml(cy.read_text(encoding="utf-8")) if cy.exists() else None) or default_policy()
    out = Path(ctx.paths.ap) / "mode_db" / "rag.db"
    chunk_select.ingest_policy(ctx, pol, out, Path(ctx.paths.ap) / "mode_db" / "chunking.yaml")
    return out


def _ranks(ctx: Ctx, db: Path, dev: list) -> dict:
    """問 ID → 根拠がそろった順位（検索だけ・LLM なし）。"""
    return {k: v["rank_all"] for k, v in chunk_select.evaluate_retrieval(ctx, db, dev)["per_question"].items()}


def _points(res: dict) -> dict:
    return {q: (sum(v) / len(v) if v else 0.0) for q, v in (res.get("per_question") or {}).items()}


def _switch_stats(edb_path, normal_run: int, agent_runs: list, adaptive_run: int) -> dict:
    """切り替えの適合率・再現率。「エージェントが要る問」= agent の点が normal より高い問（agent を回した問の中で）。"""
    import contextlib as _c
    import evaldb

    def by_q(db, run_id):
        acc: dict = {}
        for qid, sc, correct, agent in db.execute("SELECT qid, score, correct, agent_used FROM results WHERE run_id=?", (run_id,)):
            a = acc.setdefault(qid, {"pts": [], "agent": 0})
            a["pts"].append(sc if sc is not None else float(correct or 0))
            a["agent"] = max(a["agent"], int(agent or 0))
        return {q: (sum(a["pts"]) / len(a["pts"]), a["agent"]) for q, a in acc.items()}

    with _c.closing(evaldb.connect(edb_path)) as db:
        nm, ad = by_q(db, normal_run), by_q(db, adaptive_run)
        ag: dict = {}
        for r in agent_runs:
            ag.update(by_q(db, r))
    ids = set(nm) & set(ag) & set(ad)
    need = {q for q in ids if ag[q][0] > nm[q][0] + 1e-9}
    sw = {q for q in ids if ad[q][1]}
    tp = len(need & sw)
    return {"precision": (tp / len(sw)) if sw else None, "recall": (tp / len(need)) if need else None,
            "needed": len(need), "switched": len(sw)}


def _hard_ids(dev: list, normal_pts: dict, ranks: dict) -> list:
    out = []
    for q in dev:
        qid = q.get("id")
        if qid not in normal_pts:
            continue
        r = ranks.get(qid)
        no_top5 = (qid in ranks) and not (r and 0 < r <= 5)
        if normal_pts[qid] < 1.0 or no_top5 or q.get("qtype") in COMPLEX_TYPES:
            out.append(qid)
    return out


def _unmeasured(ctx: Ctx, reason: str) -> StageResult:
    apconfig.save_runtime(ctx.paths, {"mode": "adaptive"})
    atomic_write_json(Path(ctx.paths.ap) / "mode_decision.json",
                      {"measured": False, "mode": "adaptive", "row": None, "label": "adaptive", "reason": f"未測定: {reason}"[:300]})
    return StageResult("fallback", {"mode": "adaptive", "row": None}, f"型: 未測定のため adaptive（{reason[:100]}）")


def run(ctx: Ctx) -> StageResult:
    paths = ctx.paths
    cfg = ctx.config or {}
    max_calls = (cfg.get("runtime") or {}).get("max_calls_per_question", 12)
    recall_min_cfg = ((cfg.get("eval") or {}).get("targets") or {}).get("switch_recall", RECALL_MIN)
    dev = chunk_select.load_dev(paths)
    if not dev:
        return _unmeasured(ctx, "dev の質問が無い")
    try:
        db = _resolve_db(ctx)
        edb = Path(paths.ap) / "mode_eval.db"
        kw = {"db_path": db, "edb_path": edb}
        normal = _evaluate(ctx, "dev", 1, mode="normal", only_changed=True, questions=dev, **kw)
        npts = _points(normal)
        if not npts:
            return _unmeasured(ctx, "normal の結果が空")
        ranks = _ranks(ctx, db, dev)
        hard = _hard_ids(dev, npts, ranks)
        hard_set = set(hard)
        by_id = {q["id"]: q for q in dev}
        seed = ((cfg.get("questions") or {}).get("seed")) or 0
        good = sorted(q for q, p in npts.items() if p >= 1.0 and q not in hard_set)
        sample = sorted(random.Random(seed).sample(good, min(SAMPLE_N, len(good))))
        agent_runs, agent_pts, avg_tools = [], {}, []
        for ids in (hard, sample):
            if not ids:
                continue
            r = _evaluate(ctx, "dev", 1, mode="agent", only_changed=True, questions=[by_id[i] for i in ids], **kw)
            agent_runs.append(r.get("run_id"))
            agent_pts.update(_points(r))
            t = ((r.get("phases") or {}).get("switch") or {}).get("avg_tools")
            if t is not None:
                avg_tools.append(float(t))
        fixed = sum(1 for q, p in agent_pts.items() if p > npts[q] + 1e-9)
        broken = sum(1 for q, p in agent_pts.items() if p < npts[q] - 1e-9)
        net = fixed - broken
        adaptive = _evaluate(ctx, "dev", 1, mode="adaptive", only_changed=True, questions=dev, **kw)
        sw = _switch_stats(edb, normal.get("run_id"), agent_runs, adaptive.get("run_id"))
    except Exception as e:  # noqa: BLE001 — 評価が落ちたら adaptive のまま進む
        return _unmeasured(ctx, f"{type(e).__name__}: {e}")
    normal_score = normal.get("score", 0.0)
    calls_pq = (sum(avg_tools) / len(avg_tools) + 1.0) if avg_tools else 1.0   # 手の数 + 最後の答え〔推定〕
    dec = decide(normal_score, net, sw["recall"], calls_pq, max_calls, recall_min_cfg)
    apconfig.save_runtime(paths, {"mode": dec["mode"]})
    numbers = {"normal_score": normal_score, "n_dev": normal.get("n"), "hard_n": len(hard), "sample_n": len(sample),
               "agent_n": len(agent_pts), "fixed": fixed, "broken": broken, "net_gain": net,
               "switch_precision": sw["precision"], "switch_recall": sw["recall"], "switch_needed": sw["needed"],
               "switched": sw["switched"], "calls_per_question": calls_pq, "max_calls_per_question": max_calls,
               "thresholds": {"normal_ok": NORMAL_OK, "net_min": NET_MIN, "switch_recall_min": recall_min_cfg}}
    atomic_write_json(Path(paths.ap) / "mode_decision.json", {"measured": True, **dec, "numbers": numbers})
    return StageResult("done", {"mode": dec["mode"], "row": dec["row"]},
                       f"型: {dec['label']}（行 {dec['row']}・純増 {net}・normal {normal_score:.2f}）")
