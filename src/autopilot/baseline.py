"""S6 基準の評価（DESIGN 4章 S6）。dev を R 回ずつ答えて採点し、揺れの幅を出す。held-out は 1回（点は保管庫にだけ書く）。

- 基準は使い回しなしで全問測る（`only_changed=False`）。S7 が大きな手のあとに呼ぶときも同じ。
- DB は「資料 + 取り込みに関わるコードと設定」のハッシュで名前を付けて `.autopilot/db_cache/` に置く（3つまで）。
  戻すと指す先が戻るだけで、控えのコピーは要らない。
- 出力: `.autopilot/baseline.json`・`work/IMPROVE_BRIEF.md`（改善役に見せる唯一の報告。dev だけ）。
- 影の git が無ければ、ここで作って基準を commit する（あれば commit は S7 が決める）。
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
from pathlib import Path

from autopilot import shadow_git
from autopilot.paths import retry_io
from autopilot.stages import Ctx, StageResult
from autopilot.state import atomic_write_json, read_json

MAX_ERROR_RATE = 0.20     # エラーの問が dev のこの割合を超えたら配線の問題として止まる
KEEP_DBS = 3


# ---------------------------------------------------------------- DB（ハッシュ名・3つまで）
def _file_digest(p: Path) -> bytes:
    return hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).digest() if p.is_file() else b"-"


def db_key(ctx: Ctx) -> str:
    """資料 + 取り込みに関わるコード（src/ragkit の取り込み側）+ domain.yaml + chunking.yaml。"""
    from autopilot.state import docs_digest
    import ragkit
    h = hashlib.sha256()
    h.update(docs_digest(ctx.paths, ctx.config).encode())
    pkg = Path(ragkit.__file__).parent
    for name in ("chunk.py", "chunk_policy.py", "extract.py", "extract_text.py", "loader.py", "store.py", "embed.py"):
        h.update(name.encode() + _file_digest(pkg / name))
    for f in ("domain.yaml", "chunking.yaml"):
        h.update(f.encode() + _file_digest(ctx.paths.domain_dir / f))
    h.update(os.environ.get("RAGKIT_EMBEDDER", "").encode())
    return h.hexdigest()[:20]


def _default_ingest(ctx: Ctx, out: Path) -> None:
    from ragkit.domain import load_domain
    from ragkit.store import ingest
    dom = ctx.paths.domain_dir / "domain.yaml"
    if not dom.exists():
        dom = ctx.paths.domain_dir / "example.yaml"
    ingest(str(ctx.paths.docs_dir(ctx.config)), load_domain(dom), str(out),
           deny_globs=(ctx.config.get("safety") or {}).get("deny_globs"))


def ensure_db(ctx: Ctx, ingest_impl=None) -> Path:
    """今の資料・コード・設定に対応する DB（無ければ取り込む）。取り込みの失敗は例外。"""
    cache = ctx.paths.ap / "db_cache"
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / f"{db_key(ctx)}.db"
    if not target.exists():
        tmp = cache / f"{target.stem}.{os.getpid()}.part"
        try:
            (ingest_impl or _default_ingest)(ctx, tmp)
            retry_io(lambda: os.replace(tmp, target))
        finally:
            if tmp.exists():
                with contextlib.suppress(OSError):
                    retry_io(tmp.unlink)
    prune_db_cache(cache, keep=target)
    atomic_write_json(ctx.paths.ap / "db_pointer.json", {"db": target.name})
    return target


def prune_db_cache(cache: Path, keep: Path, limit: int = KEEP_DBS) -> None:
    dbs = sorted((p for p in cache.glob("*.db")), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in dbs[limit:]:
        if p != keep:
            with contextlib.suppress(OSError):
                retry_io(p.unlink)


# ---------------------------------------------------------------- 点のまとめ
def load_dev_rows(paths) -> list[dict]:
    p = Path(paths.eval_dir) / "questions.dev.jsonl"
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip() and not x.startswith("#")]


def _mean(v) -> float:
    return sum(v) / len(v) if v else 0.0


def summarize(ev: dict, dev_rows: list[dict], repeats: int, full: bool) -> dict:
    """評価の返り値 → 基準・比べるための数字。held-out の物は入れない。"""
    pq = ev.get("per_question") or {}
    refuse_ids = {r["id"] for r in dev_rows if r.get("expect_refuse")}
    refuse_ok = sum(1 for q in refuse_ids if pq.get(q) and _mean(pq[q]) >= 0.5)
    n = max(1, len(pq))
    changed = len(ev.get("changed_ids") or [])
    calls = ev.get("calls", 0)
    per_ans = calls / max(1, (n if full else changed) * repeats) if (full or changed) else None
    ans = (ev.get("phases") or {}).get("answer") or {}
    return {"score": ev.get("score", 0.0), "score_quarantine_zero": ev.get("score_quarantine_zero", ev.get("score", 0.0)),
            "band": ev.get("band", 1.0), "n": len(pq), "n_quarantined": ev.get("n_quarantined", 0),
            "per_question": pq, "phases": ev.get("phases") or {}, "calls": calls,
            "calls_per_answer": per_ans, "errors": ev.get("errors", 0), "error_rate": ev.get("error_rate", 0.0),
            "refuse_ok": refuse_ok, "faithful": ans.get("faithful"), "repeats": repeats,
            "mode": ev.get("mode")}


def load_baseline(paths) -> dict | None:
    return read_json(paths.ap / "baseline.json", None)


# ---------------------------------------------------------------- 段の本体
def _default_heldout(ctx: Ctx, db_path: Path, cycle: int = 0, stage: str = "S6") -> dict | None:
    from autopilot import vault
    from autopilot.evalrun import evaluate
    try:
        vault.active_vault()
    except RuntimeError:
        return None
    ev = evaluate(ctx, "heldout", 1, only_changed=False, db_path=db_path)
    row = {"stage": stage, "cycle": cycle, "score": ev["score"], "n": ev["n"]}
    vault.append_score(row)          # 点は保管庫にだけ書く
    return None                        # 呼んだ側に点を返さない


def run(ctx: Ctx, *, evaluate_fn=None, heldout_fn=None, ensure_db_fn=None) -> StageResult:
    from autopilot.evalrun import evaluate as real_evaluate
    evaluate_fn = evaluate_fn or real_evaluate
    paths, cfg = ctx.paths, ctx.config
    repeats = int((cfg.get("eval") or {}).get("repeats", 3))
    try:
        db = (ensure_db_fn or ensure_db)(ctx)
    except Exception as e:  # noqa: BLE001
        return StageResult("halt", {}, f"S6: 取り込みに失敗: {type(e).__name__}: {e}")
    ev = evaluate_fn(ctx, "dev", repeats, only_changed=False, db_path=db)
    dev_rows = load_dev_rows(paths)
    rec = summarize(ev, dev_rows, repeats, full=True)
    if rec["error_rate"] > MAX_ERROR_RATE:
        return StageResult("halt", {}, f"S6: エラーの問が {rec['error_rate']:.0%}（dev の {MAX_ERROR_RATE:.0%} 超）。配線を見てください")
    try:
        (heldout_fn or _default_heldout)(ctx, db)
    except Exception as e:  # noqa: BLE001  held-out の失敗で基準は止めない（点は書かない）
        ctx.log(f"S6: held-out の評価を飛ばしました（{type(e).__name__}）")
    atomic_write_json(paths.ap / "baseline.json", rec)
    sg = shadow_git.ShadowGit(paths.root, (cfg.get("cycle") or {}).get("tracked"))
    if not sg.exists() or not sg.head():
        shadow_git.init(paths.root, (cfg.get("cycle") or {}).get("tracked"))
        commit = shadow_git.commit("baseline")
        ctx.state.update(best_commit=commit, band=rec["band"])
    else:
        shadow_git.init(paths.root, (cfg.get("cycle") or {}).get("tracked"))
        ctx.state.update(band=rec["band"])
    try:
        from autopilot.cycle import write_brief
        write_brief(ctx, rec, dev_rows, target=None, tried=[], fail_tail=None, db_path=db)
    except Exception as e:  # noqa: BLE001  指示書が書けなくても基準は残る（S7 が毎周書き直す）
        ctx.log(f"S6: 指示書を書けませんでした（{type(e).__name__}）")
    return StageResult("done", {"baseline": str(paths.ap / "baseline.json"), "score": rec["score"], "band": rec["band"]},
                       f"S6 OK（dev {rec['score']:.3f}・揺れの幅 {rec['band']:.3f}・{rec['n']}問）")
