"""段の表（DESIGN 13章）。後のタスクは自分のモジュールを作るだけで、cli.py は触らない。

import は呼ぶときだけ（`run_stage` が名前でモジュールを遅れて読む）。まだ無い段は「未実装」で止まる。
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Any, Callable

from autopilot import state as st

STAGES = [("S0", "autopilot.preflight"), ("S1", "autopilot.extract_stage"), ("S2", "autopilot.analyze"),
          ("S3", "autopilot.qgen"), ("S4", "autopilot.chunk_select"), ("S5", "autopilot.mode_select"),
          ("S6", "autopilot.baseline"), ("S7", "autopilot.cycle"), ("S8", "autopilot.final_report")]


@dataclass
class StageResult:
    status: str = "done"          # "done" | "halt" | "fallback"
    outputs: dict = field(default_factory=dict)
    message: str = ""


@dataclass
class Ctx:
    config: dict
    paths: Any
    state: Any
    llm: Any = None
    log: Callable[[str], None] = print

    def should_stop(self) -> bool:
        return st.stop_requested(self.paths)


def module_for(name: str) -> str:
    for n, mod in STAGES:
        if n == name:
            return mod
    raise KeyError(f"知らない段: {name}")


def run_stage(name: str, ctx: Ctx) -> StageResult:
    """名前でモジュールを遅れて読み、`run(ctx)` を呼ぶ。S7 が S4・S5・S6 をやり直すときもこれだけを使う。"""
    mod_name = module_for(name)
    try:
        mod = importlib.import_module(mod_name)
    except ModuleNotFoundError as e:
        if e.name == mod_name:
            return StageResult("halt", {}, f"{name} は未実装です（{mod_name} がありません）")
        raise
    fn = getattr(mod, "run", None)
    if fn is None:
        return StageResult("halt", {}, f"{name} は未実装です（{mod_name}.run がありません）")
    res = fn(ctx)
    if not isinstance(res, StageResult):
        raise TypeError(f"{mod_name}.run は StageResult を返してください")
    return res


def run_pipeline(ctx: Ctx, hashes: dict[str, str], start: str | None = None, events=None) -> dict:
    """start（無ければ最初）から順に回す。1手が終わるたびに STOP を見る。

    返す: {"status": "done"|"halt"|"stopped", "stage": 最後に動いた段, "message": str}
    """
    names = [n for n, _ in STAGES]
    i0 = names.index(start) if start else 0
    st.clear_done(ctx.paths, names[i0:])      # 入力が変わった段から後ろは、やり直し
    last = {"status": "done", "stage": None, "message": ""}
    for name in names[i0:]:
        if ctx.should_stop():
            return {"status": "stopped", "stage": last["stage"], "message": "STOP の合図で止まりました"}
        ctx.state.update(stage=name, status="running")
        if events:
            events.append(name, "start")
        try:
            res = run_stage(name, ctx)
        except Exception as e:  # 段の中の例外は「止まる」にする。状態は残る
            res = StageResult("halt", {}, f"{name} で例外: {type(e).__name__}: {e}")
        last = {"status": "done", "stage": name, "message": res.message}
        if events:
            events.append(name, res.status, message=res.message[:200])
        if res.status == "halt":
            ctx.state.update(stage=name, status="halt")
            return {"status": "halt", "stage": name, "message": res.message}
        st.mark_done(ctx.paths, name, hashes[name], res.outputs)
        ctx.state.update(stage=name, status="done")
    last["status"] = "done"
    return last
