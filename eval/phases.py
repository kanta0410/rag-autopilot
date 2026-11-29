"""フェーズ別の点数（取り込み・検索・切り替え・答え）。eval.db の1つの run から、split ごとに集計する。

held-out も同じ関数で集計できるが、出てくるのは率と件数だけ（質問の中身は返さない）。
"""
from __future__ import annotations

import json

from scoring import MISSING

K_MAX = 10


def gold_ranks(ranked_ids: list, gold_sets: list):
    """検索結果（順位つき chunk_id）での gold の順位 → (最初に当たった順位, 全 gold がそろった順位)。
    gold なし=(None, None) / 圏外=MISSING(-1)。順位は 1 始まり。"""
    if not gold_sets:
        return None, None
    pos = {c: i for i, c in enumerate(ranked_ids, 1)}
    per = [min([pos[c] for c in gs if c in pos], default=None) for gs in gold_sets]
    found = [p for p in per if p is not None]
    return (min(found) if found else MISSING), (max(found) if len(found) == len(per) else MISSING)


def search_ids(engine, question: str, k: int = K_MAX) -> list:
    """検索の上位 k 件の chunk_id（順位順）。engine に search_ids があればそれを使う（テスト用の偽物）。"""
    f = getattr(engine, "search_ids", None)
    if f is not None:
        return list(f(question, k))
    from ragkit.search import hybrid
    hits, _ = hybrid(engine.db, engine.domain, question, k, engine.embedder)
    return [h["chunk_id"] for h in hits]


def retrieval_ranks(engine, question: str, gold_sets: list):
    return gold_ranks(search_ids(engine, question), gold_sets)


def ingest_stats(engine) -> dict:
    from ragkit.inspect_chunks import check_chunks
    res = check_chunks(engine.db, engine.domain)
    return {"chunks": res["stats"].get("chunks"), "warnings": len(res["warnings"])}


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return (sum(xs) / len(xs)) if xs else None


COLS = ("split, correct, agent_used, tool_calls, rank_first, rank_all, expect_refuse, kw_ok, refuse_ok, "
        "judge_verdict, judge_faithful, judge_refusal_ok, refused, integrity, score")


def _point_by_qid(db, run_id: int, split: str | None) -> dict:
    """問ごとの点の平均（回をまたいで）と、エージェントに切り替わったか（どれかの回で）。"""
    acc: dict = {}
    for qid, sp, sc, correct, agent in db.execute(
            "SELECT qid, split, score, correct, agent_used FROM results WHERE run_id=?", (run_id,)):
        if split is not None and (sp or "dev") != split:
            continue
        a = acc.setdefault(qid, {"pts": [], "agent": 0})
        a["pts"].append(sc if sc is not None else float(correct or 0))
        a["agent"] = max(a["agent"], int(agent or 0))
    return {q: (sum(a["pts"]) / len(a["pts"]), a["agent"]) for q, a in acc.items()}


def switch_quality(db, normal_run: int, agent_run: int, adaptive_run: int, split: str | None = None) -> dict:
    """切り替えの適合率・再現率。「エージェントが要る問」= 常にエージェントで答えた方が、通常 RAG より点が高い問。

    適合率 = 切り替えた問のうち、要る問の割合 / 再現率 = 要る問のうち、切り替えた割合。分母が 0 なら None。
    """
    nm, ag, ad = (_point_by_qid(db, r, split) for r in (normal_run, agent_run, adaptive_run))
    ids = set(nm) & set(ag) & set(ad)
    need = {q for q in ids if ag[q][0] > nm[q][0] + 1e-9}
    sw = {q for q in ids if ad[q][1]}
    tp = len(need & sw)
    return {"precision": (tp / len(sw)) if sw else None, "recall": (tp / len(need)) if need else None,
            "needed": len(need), "switched": len(sw)}


def phase_scores(db, run_id: int, split: str | None = None, normal_run: int | None = None,
                 agent_run: int | None = None) -> dict:
    """split=None なら全部。返すのは数字だけ。normal_run・agent_run があれば切り替えの適合率・再現率も入れる。"""
    rows = db.execute(f"SELECT {COLS} FROM results WHERE run_id=?", (run_id,)).fetchall()
    rows = [r for r in rows if split is None or (r[0] or "dev") == split]
    meta = db.execute("SELECT meta_json FROM runs WHERE id=?", (run_id,)).fetchone()
    meta = json.loads(meta[0] or "{}") if meta else {}
    n = len(rows)
    ing = meta.get("ingest") or {}
    out = {"n": n, "ingest": {"chunks": ing.get("chunks"), "warnings": ing.get("warnings"),
                              "integrity": _mean([r[13] for r in rows])}}
    with_gold = [r for r in rows if r[5] is not None]   # rank_all が入っている=gold あり
    out["retrieval"] = {
        "n": len(with_gold),
        "recall@5": _mean([1.0 if 0 < r[5] <= 5 else 0.0 for r in with_gold]),
        "recall@10": _mean([1.0 if 0 < r[5] <= 10 else 0.0 for r in with_gold]),
        "mrr": _mean([(1.0 / r[4]) if r[4] and r[4] > 0 else 0.0 for r in with_gold]),
    }
    out["switch"] = {"switch_rate": _mean([r[2] for r in rows]), "avg_tools": _mean([r[3] or 0 for r in rows]),
                     "precision": None, "recall": None}
    if normal_run is not None and agent_run is not None:
        out["switch"].update(switch_quality(db, normal_run, agent_run, run_id, split))
    out["score"] = _mean([r[14] for r in rows])
    ans = [r for r in rows if not r[6]]      # 断る問ではない
    ref = [r for r in rows if r[6]]
    judged = [r for r in ans if r[9] in ("correct", "partial", "wrong")]
    faith = [r for r in judged if not r[12] and r[10] is not None]   # 断っていない答えだけ
    jref = [r for r in ref if r[11] is not None]
    out["answer"] = {
        "n": len(ans),
        "rule_correct": _mean([r[1] for r in ans]),                    # 要点の文字一致+引用（今までの正解率）
        "keywords": _mean([r[7] for r in ans if r[7] is not None]),    # 要点の文字一致だけ
        "judged": len(judged),
        "judge_correct": _mean([1.0 if r[9] == "correct" else 0.0 for r in judged]),
        "judge_partial": _mean([1.0 if r[9] == "partial" else 0.0 for r in judged]),
        "judge_score": _mean([{"correct": 1.0, "partial": 0.5}.get(r[9], 0.0) for r in judged]),   # partial=0.5
        "faithful": _mean([r[10] for r in faith]),
        "refuse_n": len(ref),
        "refuse_rule": _mean([r[8] for r in ref]),
        "refuse_judge": _mean([r[11] for r in jref]),
    }
    return out


def fmt(x, pct=True) -> str:
    if x is None:
        return "-"
    return f"{x:.1%}" if pct else f"{x:.2f}"


def phase_table(ph: dict) -> list:
    """REPORT.md 用の行（フェーズ・指標・値）。"""
    i, r, s, a = ph["ingest"], ph["retrieval"], ph["switch"], ph["answer"]
    return [
        ("① 取り込み", "チャンク数 / 警告数 / 写しの integrity", f"{i['chunks'] if i['chunks'] is not None else '-'} / {i['warnings'] if i['warnings'] is not None else '-'} / {fmt(i.get('integrity'))}"),
        ("② 検索", f"recall@5 / recall@10 / MRR（gold あり {r['n']} 問）", f"{fmt(r['recall@5'])} / {fmt(r['recall@10'])} / {fmt(r['mrr'], False)}"),
        ("③ 切り替え", "エージェント切替率 / 平均道具回数", f"{fmt(s['switch_rate'])} / {fmt(s['avg_tools'], False)}"),
        ("③ 切り替え", "適合率 / 再現率", f"{fmt(s.get('precision'))} / {fmt(s.get('recall'))}"),
        ("④ 答え", f"ルール正解率（要点+引用）/ 要点だけ（{a['n']} 問）", f"{fmt(a['rule_correct'])} / {fmt(a['keywords'])}"),
        ("④ 答え", f"judge 正解率 / partial=0.5 の点 / faithful（判定 {a['judged']} 問）", f"{fmt(a['judge_correct'])} / {fmt(a['judge_score'])} / {fmt(a['faithful'])}"),
        ("④ 答え", f"断る問の正しさ ルール / judge（{a['refuse_n']} 問）", f"{fmt(a['refuse_rule'])} / {fmt(a['refuse_judge'])}"),
    ]
