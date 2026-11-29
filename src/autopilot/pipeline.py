"""通しの入口（DESIGN 13章）: 段の表を回す・段ごとの時間と呼び出しの数を数える。

cli.py の `run` / `resume` と tests/test_ap_e2e.py が使う。段の中身は stages.py の表に従い、ここでは増やさない。
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from autopilot import state as st
from autopilot.events import EventLog
from autopilot.stages import STAGES, Ctx, run_pipeline


def run_all(ctx: Ctx, *, resume: bool = False, start: str | None = None) -> dict:
    """最初（または start・resume なら done が無い最初の段）から S8 まで回す。返すのは run_pipeline と同じ形。"""
    hashes = st.stage_hashes(ctx.paths, ctx.config)
    if resume and not start:
        start = st.first_pending(ctx.paths, hashes)
        if start is None:
            return {"status": "done", "stage": None, "message": "全部の段が済んでいます"}
    ctx.state.update(run_id=ctx.state.read().get("run_id") or "run")
    return run_pipeline(ctx, hashes, start=start, events=EventLog(ctx.paths.events_file))


def _epoch(t: str) -> float:
    return time.mktime(time.strptime(t, "%Y-%m-%dT%H:%M:%S"))


def stage_stats(paths) -> dict:
    """{段: {"sec": 秒, "calls": 呼び出し回数, "by_role": {役: 回数}}}。events.jsonl と calls.jsonl だけから数える（実測）。

    時刻の粒度は 1秒。段が複数回動いた（resume・S7 の中の S4〜S6 のやり直し）ときは、開始から終了までを足す。
    """
    events = EventLog(paths.events_file).read()
    calls: list[dict] = []
    if Path(paths.calls_file).exists():
        for line in Path(paths.calls_file).read_text(encoding="utf-8").splitlines():
            try:
                calls.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    out: dict = {}
    open_at: dict = {}
    for e in events:
        s, ev = e.get("stage"), e.get("event")
        if s not in dict(STAGES):
            continue
        if ev == "start":
            open_at[s] = _epoch(e["t"])
        elif ev in ("done", "halt", "fallback") and s in open_at:
            t0, t1 = open_at.pop(s), _epoch(e["t"])
            rec = out.setdefault(s, {"sec": 0.0, "calls": 0, "by_role": {}, "ok": True})
            rec["sec"] += max(0.0, t1 - t0)
            rec["ok"] = ev != "halt"
            for c in calls:
                if t0 - 1 <= c.get("time", 0) <= t1 + 1:
                    rec["calls"] += 1
                    r = c.get("role", "?")
                    rec["by_role"][r] = rec["by_role"].get(r, 0) + 1
    return out
