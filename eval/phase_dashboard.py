"""eval.db の全 run を読み、フェーズ別の点数を時系列に並べた自己完結 HTML（SVG 手書き・外部の読み込みなし）を書く。

  python eval/phase_dashboard.py [--eval-db data/eval.db] [--out eval/phase_dashboard.html]

横軸 = run の順番。同じ質問セット・設定（方式・LLM・モデル・judge・問数）の run が2つ以上あれば、
その範囲に最小〜最大の帯と平均の破線を描く（揺れの幅を見る）。held-out は率だけ（質問の中身は読まない）。
"""
from __future__ import annotations

import html
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "eval") not in sys.path:
    sys.path.insert(0, str(ROOT / "eval"))

from phases import phase_scores  # noqa: E402

METRICS = [  # (見出し, 取り出し方)
    ("② 検索 recall@5", lambda p: p["retrieval"]["recall@5"]),
    ("② 検索 recall@10", lambda p: p["retrieval"]["recall@10"]),
    ("② 検索 MRR", lambda p: p["retrieval"]["mrr"]),
    ("③ 切り替え率", lambda p: p["switch"]["switch_rate"]),
    ("④ ルール正解率", lambda p: p["answer"]["rule_correct"]),
    ("④ judge 点（partial=0.5）", lambda p: p["answer"]["judge_score"]),
    ("④ faithful 率", lambda p: p["answer"]["faithful"]),
    ("④ 断る問の正しさ（ルール）", lambda p: p["answer"]["refuse_rule"]),
]
COLORS = {"adaptive": "#2563eb", "normal": "#d97706", "agent": "#059669"}
W, H, PL, PR, PT, PB = 360, 190, 38, 10, 22, 26


def load_runs(eval_db: str) -> list:
    db = sqlite3.connect(eval_db)
    out = []
    for rid, mode, started, meta_json in db.execute("SELECT id, mode, started_at, meta_json FROM runs ORDER BY id").fetchall():
        meta = json.loads(meta_json or "{}")
        key = json.dumps([mode, meta.get("questions"), meta.get("n"), meta.get("llm"), meta.get("model"),
                          meta.get("judge"), meta.get("split")], ensure_ascii=False)
        out.append({"id": rid, "mode": mode, "started": started, "key": key,
                    "dev": phase_scores(db, rid, "dev"), "heldout": phase_scores(db, rid, "heldout")})
    db.close()
    return out


def chart(title: str, runs: list, split: str, getter) -> str:
    n = len(runs)
    xs = {r["id"]: i for i, r in enumerate(runs)}
    vals = {}
    for r in runs:
        if r[split]["n"]:
            try:
                v = getter(r[split])
            except (KeyError, TypeError):
                v = None
            if v is not None:
                vals[r["id"]] = v
    top = max([1.0] + list(vals.values()))

    def X(i):
        return PL + (W - PL - PR) * (i / (n - 1) if n > 1 else 0.5)

    def Y(v):
        return PT + (H - PT - PB) * (1 - v / top)

    s = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{html.escape(title)}">'
         f'<text x="{PL}" y="14" class="t">{html.escape(title)}</text>']
    for g in (0, 0.5, 1.0):
        s.append(f'<line x1="{PL}" x2="{W - PR}" y1="{Y(g):.1f}" y2="{Y(g):.1f}" class="g"/>'
                 f'<text x="{PL - 4}" y="{Y(g) + 3:.1f}" class="a" text-anchor="end">{g:g}</text>')
    if runs:
        s.append(f'<text x="{PL}" y="{H - 8}" class="a">run #{runs[0]["id"]}</text>'
                 f'<text x="{W - PR}" y="{H - 8}" class="a" text-anchor="end">#{runs[-1]["id"]}</text>')
    groups = {}
    for r in runs:
        if r["id"] in vals:
            groups.setdefault((r["key"], r["mode"]), []).append(r)
    for (_, mode), rs in groups.items():
        c = COLORS.get(mode, "#6b7280")
        if len(rs) >= 2:
            vs = [vals[r["id"]] for r in rs]
            x0, x1 = X(xs[rs[0]["id"]]), X(xs[rs[-1]["id"]])
            mean = sum(vs) / len(vs)
            s.append(f'<rect x="{x0 - 3:.1f}" y="{Y(max(vs)):.1f}" width="{x1 - x0 + 6:.1f}" '
                     f'height="{max(Y(min(vs)) - Y(max(vs)), 1):.1f}" fill="{c}" opacity=".18">'
                     f'<title>{mode}: 平均 {mean:.3f} / 最小 {min(vs):.3f} / 最大 {max(vs):.3f}（{len(vs)} run）</title></rect>')
            s.append(f'<line x1="{x0 - 3:.1f}" x2="{x1 + 3:.1f}" y1="{Y(mean):.1f}" y2="{Y(mean):.1f}" '
                     f'stroke="{c}" stroke-dasharray="4 3"/>')
    for mode in sorted({r["mode"] for r in runs}):
        pts = [(X(xs[r["id"]]), Y(vals[r["id"]]), r) for r in runs if r["mode"] == mode and r["id"] in vals]
        c = COLORS.get(mode, "#6b7280")
        if len(pts) > 1:
            s.append(f'<polyline fill="none" stroke="{c}" stroke-width="1.5" '
                     f'points="{" ".join(f"{x:.1f},{y:.1f}" for x, y, _ in pts)}"/>')
        for x, y, r in pts:
            s.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="{c}">'
                     f'<title>run #{r["id"]} {mode} {r["started"]}: {vals[r["id"]]:.3f}</title></circle>')
    if not vals:
        s.append(f'<text x="{W / 2}" y="{H / 2}" class="a" text-anchor="middle">データなし</text>')
    s.append("</svg>")
    return "".join(s)


def ingest_table(runs: list) -> str:
    rows = [r for r in runs if r["dev"]["ingest"]["chunks"] is not None or r["heldout"]["ingest"]["chunks"] is not None]
    if not rows:
        return '<p class="a">記録なし（この仕組みを足す前の run）</p>'
    body = "".join(
        f'<tr><td>#{r["id"]}</td><td>{r["mode"]}</td><td>{(r["dev"]["ingest"]["chunks"] if r["dev"]["n"] else r["heldout"]["ingest"]["chunks"])}</td>'
        f'<td>{(r["dev"]["ingest"]["warnings"] if r["dev"]["n"] else r["heldout"]["ingest"]["warnings"])}</td></tr>'
        for r in rows[-12:])
    return f"<table><tr><th>run</th><th>方式</th><th>チャンク数</th><th>警告数</th></tr>{body}</table>"


CSS = """:root{--bg:#fff;--fg:#111;--mu:#6b7280;--gr:#e5e7eb}
@media(prefers-color-scheme:dark){:root{--bg:#111827;--fg:#f3f4f6;--mu:#9ca3af;--gr:#374151}}
body{background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,sans-serif;margin:0 auto;padding:16px;max-width:1200px}
h1{font-size:20px}h2{font-size:16px;margin-top:28px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:12px}
svg{width:100%;height:auto;border:1px solid var(--gr);border-radius:6px}
.t{font-size:12px;font-weight:600;fill:var(--fg)}.a{font-size:10px;fill:var(--mu);color:var(--mu)}
.g{stroke:var(--gr)}table{border-collapse:collapse}td,th{border:1px solid var(--gr);padding:2px 8px;text-align:right}
.lg span{margin-right:14px}.lg i{display:inline-block;width:10px;height:10px;margin-right:4px;border-radius:50%}"""


def build_dashboard(eval_db: str, out_html: str) -> str:
    runs = load_runs(eval_db)
    legend = "".join(f'<span><i style="background:{c}"></i>{m}</span>' for m, c in COLORS.items())
    parts = [f'<!doctype html><html lang="ja"><head><meta charset="utf-8">'
             f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>フェーズ別ダッシュボード</title>'
             f'<style>{CSS}</style></head><body><h1>フェーズ別の点数（run {len(runs)} 件）</h1>'
             f'<p class="a">横軸は run の順番。帯＝同じ質問セット・設定の run の最小〜最大、破線＝平均。held-out は率だけ。</p>'
             f'<p class="lg">{legend}</p><h2>① 取り込み</h2>{ingest_table(runs)}']
    for split, label in (("dev", "dev"), ("heldout", "held-out（率だけ）")):
        parts.append(f'<h2>{label}</h2><div class="grid">' + "".join(chart(t, runs, split, g) for t, g in METRICS) + "</div>")
    parts.append("</body></html>")
    Path(out_html).write_text("".join(parts), encoding="utf-8")
    return out_html


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--eval-db", default="data/eval.db")
    ap.add_argument("--out", default="eval/phase_dashboard.html")
    a = ap.parse_args()
    print(build_dashboard(a.eval_db, a.out))
