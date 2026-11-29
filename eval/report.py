"""eval.db → REPORT.md と last_summary.json。

REPORT.md には、dev の不正解だけ質問の中身を書く。held-out は件数と率だけ（Claude Code が見ながら直さないため）。
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from pathlib import Path

from phases import phase_scores, phase_table
from scoring import MISSING, bucket


def latest_runs(db) -> dict:
    rows = db.execute("SELECT MAX(id), mode FROM runs GROUP BY mode").fetchall()
    return {mode: rid for rid, mode in rows}


def aggregate(db, run_id: int, exclude_heldout: bool = False) -> dict:
    rows = db.execute("""SELECT split, tier, correct, agent_used, tool_calls, first_hit_step, evidence_recall, sec
                         FROM results WHERE run_id=?""", (run_id,)).fetchall()
    if exclude_heldout:
        rows = [r for r in rows if (r[0] or "dev") != "heldout"]
    n = len(rows)
    if not n:
        return {"n": 0}

    def rate(sel):
        k = [r for r in sel]
        return {"n": len(k), "correct": sum(r[2] for r in k), "rate": (sum(r[2] for r in k) / len(k)) if k else None}
    by_tier = defaultdict(list)
    for r in rows:
        by_tier[r[1] or "?"].append(r)
    dist = defaultdict(int)
    for r in rows:
        step = r[5]
        dist[bucket(step if step is not None else None, bool(r[3]))] += 1
    return {
        "n": n,
        "correct_rate": sum(r[2] for r in rows) / n,
        "switch_rate": sum(r[3] for r in rows) / n,
        "avg_tools": sum(r[4] or 0 for r in rows) / n,
        "evidence_recall": sum(r[6] or 0 for r in rows) / n,
        "avg_sec": sum(r[7] or 0 for r in rows) / n,
        "splits": {s: rate([r for r in rows if (r[0] or "dev") == s]) for s in sorted({(r[0] or "dev") for r in rows})},
        "by_tier": {t: {"n": len(v), "correct_rate": sum(x[2] for x in v) / len(v), "switch_rate": sum(x[3] for x in v) / len(v)}
                    for t, v in sorted(by_tier.items())},
        "first_hit_dist": dict(dist),
    }


def pct(x) -> str:
    return "-" if x is None else f"{x:.1%}"


def build_report(eval_db: str, out_md: str, out_json: str | None = None, primary: str = "adaptive", show_heldout: bool = False) -> dict:
    db = sqlite3.connect(eval_db)
    runs = latest_runs(db)
    full = {m: aggregate(db, rid) for m, rid in runs.items()}                       # last_summary.json 用（held-out を含む）
    stats = full if show_heldout else {m: aggregate(db, rid, True) for m, rid in runs.items()}   # REPORT.md 用
    L = ["# 評価レポート", "", f"- eval.db: `{Path(eval_db).name}` / 主な方式: `{primary}`", "",
         "## 方式の比較（各方式の直近の run）", "",
         "| 方式 | 問数 | 正解率 | エージェント切替率 | 平均道具回数 | 根拠再現率 | 平均秒 |", "|---|---:|---:|---:|---:|---:|---:|"]
    for m, s in stats.items():
        if s["n"]:
            L.append(f"| {m} | {s['n']} | {pct(s['correct_rate'])} | {pct(s['switch_rate'])} | {s['avg_tools']:.2f} | {pct(s['evidence_recall'])} | {s['avg_sec']:.1f} |")
    p = stats.get(primary) or next(iter(stats.values()), {"n": 0})
    if p["n"]:
        rid0 = runs[primary] if primary in runs else next(iter(runs.values()))
        L += ["", f"## フェーズ別（{primary}・dev）", "", "| フェーズ | 指標 | 値 |", "|---|---|---|"]
        L += [f"| {a} | {b} | {c} |" for a, b, c in phase_table(phase_scores(db, rid0, "dev"))]
        if show_heldout:
            L += ["", f"## フェーズ別（{primary}・held-out。率だけ）", "", "| フェーズ | 指標 | 値 |", "|---|---|---|"]
            L += [f"| {a} | {b} | {c} |" for a, b, c in phase_table(phase_scores(db, rid0, "heldout"))]
        L += ["", f"## 分け方別の正解率（{primary}）", "", "| 分け方 | 問数 | 正解 | 正解率 |", "|---|---:|---:|---:|"]
        for sp, v in p["splits"].items():
            if sp == "heldout" and not show_heldout:
                continue
            L.append(f"| {sp} | {v['n']} | {v['correct']} | {pct(v['rate'])} |")
        L += ["", f"## 段階別（{primary}）", "", "| 段階 | 問数 | 正解率 | 切替率 |", "|---|---:|---:|---:|"]
        for t, v in p["by_tier"].items():
            L.append(f"| {t} | {v['n']} | {pct(v['correct_rate'])} | {pct(v['switch_rate'])} |")
        L += ["", f"## 正解チャンクが何手目で届いたか（{primary}）", ""]
        for k, c in sorted(p["first_hit_dist"].items()):
            L.append(f"- {k}: {c}問")
        rid = runs[primary]
        fails = db.execute("""SELECT qid, tier, question, fail_reason, answer, agent_used, tool_calls FROM results
                              WHERE run_id=? AND correct=0 AND COALESCE(split,'dev')='dev' ORDER BY qid""", (rid,)).fetchall()
        L += ["", f"## dev の不正解（{len(fails)} 問。直す対象はここだけ）", ""]
        for q in fails:
            L += [f"### {q[0]}（段階 {q[1]}）{q[2]}", f"- 理由: {q[3]} / エージェント: {'あり' if q[5] else 'なし'} / 道具 {q[6]}回",
                  f"- 答え: {(q[4] or '(なし)')[:200]}", ""]
        held = p["splits"].get("heldout")
        if held and show_heldout:
            L += ["## held-out", "", f"- {held['n']} 問・正解 {held['correct']}・正解率 {pct(held['rate'])}（中身は出さない。見ながら直さない）", ""]
    if not show_heldout:
        L += ["- held-out の結果はこのレポートに含めない（見ながら直さないため）。人が見るときは `--with-heldout`。", ""]
    L.append("")
    Path(out_md).write_text("\n".join(L), encoding="utf-8")
    summary = {"primary": primary, "modes": {m: {k: v for k, v in s.items() if k != "first_hit_dist"} for m, s in full.items()}}
    summary["phases"] = {m: {sp: phase_scores(db, rid, sp) for sp in ("dev", "heldout")} for m, rid in runs.items()}
    if out_json:
        Path(out_json).write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval-db", default="data/eval.db")
    ap.add_argument("--out", default="eval/REPORT.md")
    ap.add_argument("--json", default="eval/last_summary.json")
    ap.add_argument("--primary", default="adaptive")
    ap.add_argument("--with-heldout", action="store_true", help="人が見る用。held-out の率を載せる")
    a = ap.parse_args()
    s = build_report(a.eval_db, a.out, a.json, a.primary, a.with_heldout)
    print(json.dumps({m: {"correct_rate": v.get("correct_rate"), "switch_rate": v.get("switch_rate")} for m, v in s["modes"].items()}, ensure_ascii=False))
