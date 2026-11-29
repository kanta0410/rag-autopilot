"""S8 仕上げ（DESIGN 4章 S8・AGENTS_PLAN R12）と `ap report`。

- held-out を `eval.repeats` 回ずつ答えて採点し、dev と並べる（率・件数・95% 区間）。
- 隔離を除いた点と、隔離を 0点として分母に残した点の両方を出す。dev と held-out の差が 10点を超えたら印をつける。
- 弁護役と論破役（R12・別々に起こす）に、レポートの下書きと数字を見せ、指摘をレポートの末尾に付ける。
  held-out の質問文・答えは渡さない（率・件数・区間だけ）。監査が落ちてもレポートは出す（「監査は未実施」）。
- 出力: .autopilot/reports/FINAL_REPORT.md・final.json。利用者の git には commit しない・push しない。
"""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

from autopilot import vault
from autopilot.stages import Ctx, StageResult
from autopilot.state import atomic_write_json, atomic_write_text, read_json

PROMPTS = Path(__file__).resolve().parent / "prompts"
GAP_FLAG = 0.10
TARGET_MAP = [  # (目標の名前, フェーズ, キー, 見せる名前)
    ("integrity", "ingest", "integrity", "取り込み: 写しの根拠が資料にある率"),
    ("recall_at_10", "retrieval", "recall@10", "検索: recall@10"),
    ("recall_at_5", "retrieval", "recall@5", "検索: recall@5"),
    ("switch_recall", "switch", "recall", "切り替え: 再現率"),
    ("judge_score", "answer", "judge_score", "答え: 採点の点"),
    ("faithful", "answer", "faithful", "答え: 根拠に忠実"),
    ("refuse", "answer", "refuse_rule", "答え: 断るべき問で断った率"),
]
NOT_DONE = [
    "質問は自動で作られたもので、人が書いた質問ではありません（自分の質問を 10問足すと数字の意味が上がります）",
    "スキャンした PDF・Word・Excel は読んでいません（未対応）",
    "資料が増えたあとの再測定はしていません（資料を変えたら `ap run` をやり直してください）",
    "枠・費用の実数は測っていません（呼び出しの回数だけ記録しています）",
]


def wilson(p: float, n: int, z: float = 1.96) -> tuple[float, float]:
    """率 p・件数 n の 95% 区間（Wilson）。n=0 は (0,1)。"""
    if n <= 0:
        return 0.0, 1.0
    p = min(1.0, max(0.0, p))
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (c - h) / d), min(1.0, (c + h) / d)


def _pct(x) -> str:
    return "未測定" if x is None else f"{x * 100:.1f}%"


def _get(d: dict | None, *keys):
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def _split_summary(ev: dict | None) -> dict | None:
    if not ev:
        return None
    n = ev.get("n", 0)
    lo, hi = wilson(ev.get("score", 0.0), n)
    return {"score": ev.get("score"), "score_quarantine_zero": ev.get("score_quarantine_zero", ev.get("score")),
            "n": n, "n_quarantined": ev.get("n_quarantined", 0), "ci95": [round(lo, 4), round(hi, 4)],
            "band": ev.get("band"), "calls": ev.get("calls", 0), "errors": ev.get("errors", 0),
            "mode": ev.get("mode"), "phases": ev.get("phases") or {}}


def _unmet(phases: dict, targets: dict) -> list[dict]:
    out = []
    for tname, ph, key, label in TARGET_MAP:
        goal = targets.get(tname)
        val = _get(phases, ph, key)
        if goal is None or val is None:
            continue
        if val < goal:
            out.append({"name": tname, "label": label, "value": round(val, 4), "target": goal})
    return out


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


def collect(ctx: Ctx, dev: dict | None, heldout: dict | None, heldout_error: str | None) -> dict:
    paths, cfg = ctx.paths, ctx.config
    ap = Path(paths.ap)
    cycles = _rows(ap / "cycles.jsonl")
    dec: dict = {}
    for r in cycles:
        d = r.get("decision") or "?"
        dec[d] = dec.get(d, 0) + 1
    quar = _rows(Path(paths.eval_dir) / "quarantine.jsonl")
    reasons: dict = {}
    for q in quar:
        reasons[q.get("class", "?")] = reasons.get(q.get("class", "?"), 0) + 1
    calls = 0
    if Path(paths.calls_file).exists():
        calls = sum(1 for x in Path(paths.calls_file).read_text(encoding="utf-8").splitlines() if x.strip())
    base = read_json(ap / "baseline.json", {}) or {}
    mode = read_json(ap / "mode_decision.json", {}) or {}
    chunk = read_json(ap / "chunk_select.json", {}) or {}
    targets = (cfg.get("eval") or {}).get("targets") or {}
    gap = None
    if dev and heldout:
        gap = round((dev["score"] or 0) - (heldout["score"] or 0), 4)
    return {
        "dev": dev, "heldout": heldout, "heldout_error": heldout_error,
        "gap_dev_minus_heldout": gap, "gap_flag": bool(gap is not None and abs(gap) > GAP_FLAG),
        "baseline": {"score": base.get("score"), "band": base.get("band"), "n": base.get("n")},
        "cycles": {"total": len(cycles), "by_decision": dec},
        "quarantine": {"n": len({q.get("id") for q in quar}), "by_class": reasons},
        "mode": {"selected": mode.get("mode"), "measured": mode.get("measured"), "label": mode.get("label"),
                 "reason": mode.get("reason")},
        "chunking": {"selected": chunk.get("selected"), "gain_questions": chunk.get("gain_questions")},
        "targets": targets,
        "unmet_dev": _unmet((dev or {}).get("phases") or {}, targets),
        "unmet_heldout": _unmet((heldout or {}).get("phases") or {}, targets),
        "calls_total": calls, "profile": cfg.get("profile"), "repeats": (cfg.get("eval") or {}).get("repeats"),
        "not_done": NOT_DONE,
    }


def _phase_lines(title: str, ph: dict) -> list[str]:
    ans = ph.get("answer") or {}
    return [f"**{title}**", "",
            "| フェーズ | 数字 |", "|---|---|",
            f"| 取り込み | チャンク {_get(ph, 'ingest', 'chunks')}・警告 {_get(ph, 'ingest', 'warnings')}・根拠の整合 {_pct(_get(ph, 'ingest', 'integrity'))} |",
            f"| 検索 | recall@5 {_pct(_get(ph, 'retrieval', 'recall@5'))}・recall@10 {_pct(_get(ph, 'retrieval', 'recall@10'))}・MRR {_get(ph, 'retrieval', 'mrr')} |",
            f"| 切り替え | 切り替わった率 {_pct(_get(ph, 'switch', 'switch_rate'))}・再現率 {_pct(_get(ph, 'switch', 'recall'))}（`未測定` は比べる対象が無い） |",
            f"| 答え | 採点の点 {_pct(ans.get('judge_score'))}・根拠に忠実 {_pct(ans.get('faithful'))}・断るべき問で断った {_pct(ans.get('refuse_rule'))} |", ""]


def render(f: dict) -> str:
    dev, ho = f.get("dev"), f.get("heldout")
    L = ["# 最終レポート（rag-autopilot）", "",
         "> 質問は自動で作られたものです。点は「あなたの資料・この質問」での数字で、実際の利用での精度の保証ではありません。", "",
         "## 1. 結論", ""]
    if ho:
        L.append(f"- **held-out（改善に使っていない質問）: {_pct(ho['score'])}（{ho['n']}問・95% 区間 {_pct(ho['ci95'][0])}〜{_pct(ho['ci95'][1])}）**")
    else:
        L.append(f"- held-out: **未測定**（{f.get('heldout_error') or '理由不明'}）")
    if dev:
        L.append(f"- dev（改善に使った質問）: {_pct(dev['score'])}（{dev['n']}問・95% 区間 {_pct(dev['ci95'][0])}〜{_pct(dev['ci95'][1])}・揺れの幅 {_pct(dev.get('band'))}）")
        L.append(f"- 隔離を 0点として分母に残した dev: {_pct(dev['score_quarantine_zero'])}（隔離 {dev['n_quarantined']}問）")
    L.append(f"- 基準（改善の前）の dev: {_pct(f['baseline'].get('score'))}")
    if f["gap_flag"]:
        L += ["", f"> **注意: dev と held-out の差が {abs(f['gap_dev_minus_heldout']) * 100:.1f}点（10点超）です。** "
                  "dev に合わせすぎている疑いがあります。held-out の数字のほうを信じてください。"]
    L += ["", "## 2. dev と held-out を並べる", "",
          "| | 点（隔離を除く） | 点（隔離を 0点で残す） | 問数 | 95% 区間 | 呼び出し |", "|---|---|---|---|---|---|"]
    for name, s in (("dev", dev), ("held-out", ho)):
        if s:
            L.append(f"| {name} | {_pct(s['score'])} | {_pct(s['score_quarantine_zero'])} | {s['n']} | "
                     f"{_pct(s['ci95'][0])}〜{_pct(s['ci95'][1])} | {s['calls']} |")
        else:
            L.append(f"| {name} | 未測定 | 未測定 | - | - | - |")
    L += ["", f"（1問の点は repeats={f.get('repeats')} 回の平均。区間は問の数だけから出した目安。呼び出し 0 は、前の測定の答えを使い回した印）", "", "## 3. フェーズ別", ""]
    if dev:
        L += _phase_lines("dev", dev["phases"])
    if ho:
        L += _phase_lines("held-out", ho["phases"])
    L += ["## 4. 届かなかった目標", ""]
    for name, key in (("dev", "unmet_dev"), ("held-out", "unmet_heldout")):
        items = f[key]
        if not items:
            L.append(f"- {name}: 測れた範囲では、すべての目標に届いています" if (f.get("dev") if name == 'dev' else ho) else f"- {name}: 未測定")
        for u in items:
            L.append(f"- {name}: {u['label']} = {_pct(u['value'])}（目標 {_pct(u['target'])}）")
    c = f["cycles"]
    L += ["", "## 5. 何をしたか", "",
          f"- チャンクの切り方: {f['chunking'].get('selected')}（C0 との差 {f['chunking'].get('gain_questions')} 問分）",
          f"- 型: {f['mode'].get('selected')}（{'測定' if f['mode'].get('measured') else '未測定'}）",
          f"- 改善サイクル: {c['total']} 周・内訳 {json.dumps(c['by_decision'], ensure_ascii=False)}",
          f"- 隔離した問: {f['quarantine']['n']} 問・理由の種類 {json.dumps(f['quarantine']['by_class'], ensure_ascii=False)}"
          "（隔離は「上がった」に数えていません）",
          f"- LLM の呼び出しの合計: {f['calls_total']} 回（`.autopilot/calls.jsonl` の行数）",
          "", "## 6. やっていないこと", ""]
    L += [f"- {x}" for x in f["not_done"]]
    L += ["", "直したコードを残すなら、自分で commit してください（この道具は利用者の git に commit しません・push もしません）。", ""]
    return "\n".join(L)


def _audit(ctx: Ctx, draft: str, final: dict) -> tuple[list[dict], str]:
    """(指摘の一覧, 状態)。held-out の質問文・答えは final にも draft にも入っていない。"""
    pool = ctx.llm
    prompt = ("## レポートの下書き\n" + draft + "\n\n## final.json（数字の全部）\n"
              + json.dumps(final, ensure_ascii=False, indent=1, default=str))
    out: list[dict] = []
    ok = 0
    for role, name in (("defender", "auditor_defender.md"), ("critic", "auditor_critic.md")):
        system = (PROMPTS / name).read_text(encoding="utf-8")
        try:
            obj = pool.call_json("auditor", system, prompt, ["findings"])
        except Exception as e:  # noqa: BLE001  監査が落ちてもレポートは出す
            ctx.log(f"S8: 監査（{role}）に失敗: {type(e).__name__}")
            obj = None
        if obj:
            ok += 1
            out.append({"role": role, "findings": obj.get("findings") or [], "top3": obj.get("top3") or []})
    return out, ("audited" if ok == 2 else "partial" if ok == 1 else "unaudited")


def render_audit(audits: list[dict], status: str) -> str:
    if status == "unaudited":
        return "\n## 7. 監査\n\n**監査は未実施です**（監査役を呼べませんでした）。数字は上のとおりで、文の点検はされていません。\n"
    L = ["", "## 7. 監査（弁護役と論破役の指摘。本文は書き換えていません）", ""]
    if status == "partial":
        L += ["**片方の監査役しか動きませんでした。**", ""]
    for a in audits:
        L.append(f"### {'弁護役' if a['role'] == 'defender' else '論破役'}")
        if not a["findings"]:
            L.append("- 指摘なし")
        for x in a["findings"]:
            if isinstance(x, dict):
                L.append(f"- [{x.get('verdict', '?')}] {x.get('claim', '')}（{x.get('number_ref', '-')}）→ {x.get('fix', '')}")
        for t in a["top3"]:
            L.append(f"  - 最初に知ること: {t}")
        L.append("")
    return "\n".join(L)


def _ensure_vault(ctx: Ctx) -> bool:
    try:
        vault.active_vault()
        return True
    except RuntimeError:
        found = vault.find_vault(ctx.paths.root)
        if found:
            vault.use_vault(found)
            return True
        return False


def real_leaks(text: str) -> list[str]:
    """vault.find_leaks のうち、表の罫線（`|---|`）や空白だけの偶然の一致を除いたもの。"""
    return [h for h in vault.find_leaks(text) if len(re.sub(r"[\s|\-:]", "", h)) >= 6]


def run(ctx: Ctx, *, evaluate_fn=None, ensure_db_fn=None, audit=True) -> StageResult:
    from autopilot.baseline import ensure_db
    from autopilot.evalrun import evaluate as real_evaluate
    evaluate_fn = evaluate_fn or real_evaluate
    paths = ctx.paths
    repeats = int((ctx.config.get("eval") or {}).get("repeats", 3))
    try:
        db = (ensure_db_fn or ensure_db)(ctx)
    except Exception as e:  # noqa: BLE001
        return StageResult("halt", {}, f"S8: 取り込みに失敗: {type(e).__name__}: {e}")
    dev = None
    try:
        dev = _split_summary(evaluate_fn(ctx, "dev", repeats, only_changed=True, db_path=db))
    except Exception as e:  # noqa: BLE001
        ctx.log(f"S8: dev の評価に失敗: {type(e).__name__}: {e}")
    heldout, herr = None, None
    if not _ensure_vault(ctx):
        herr = "保管庫（held-out）が見つかりません"
    else:
        try:
            heldout = _split_summary(evaluate_fn(ctx, "heldout", repeats, only_changed=False, db_path=db))
            if heldout:
                vault.append_score({"stage": "S8", "score": heldout["score"], "n": heldout["n"]})
        except Exception as e:  # noqa: BLE001
            herr = f"評価に失敗: {type(e).__name__}"
    if heldout:
        heldout.pop("per_question", None)
    final = collect(ctx, dev, heldout, herr)
    draft = render(final)
    if _ensure_vault(ctx):
        leaks = real_leaks(draft)
        if leaks:
            return StageResult("halt", {}, f"S8: レポートに held-out の断片があります（{len(leaks)} 件）。出さずに止めました")
    audits, status = ([], "unaudited")
    if audit:
        audits, status = _audit(ctx, draft, final)
    final["audit"] = {"status": status, "n_roles": len(audits)}
    text = draft + render_audit(audits, status)
    rdir = Path(paths.ap) / "reports"
    rdir.mkdir(parents=True, exist_ok=True)
    atomic_write_text(rdir / "FINAL_REPORT.md", text)
    atomic_write_json(rdir / "final.json", {**final, "audits": audits})
    msg = (f"S8 OK（held-out {_pct(heldout['score']) if heldout else '未測定'}・dev {_pct(dev['score']) if dev else '未測定'}・"
           f"監査 {status}）。レポート: {rdir / 'FINAL_REPORT.md'}")
    return StageResult("done", {"report": str(rdir / "FINAL_REPORT.md"), "final": str(rdir / "final.json")}, msg)


def main(ctx: Ctx, argv=None) -> int:
    """`ap report`: できているレポートを出す。"""
    p = Path(ctx.paths.ap) / "reports" / "FINAL_REPORT.md"
    if not p.exists():
        print("まだレポートがありません。`ap run` の S8 のあとに出ます。", file=sys.stderr)
        return 2
    print(p.read_text(encoding="utf-8"))
    return 0
