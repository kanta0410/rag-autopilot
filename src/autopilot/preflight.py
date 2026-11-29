"""S0 準備（DESIGN 4章 S0）。どれか 1つでも いいえ なら halt（終了コード 2）。足りないものを 1行ずつ出す。"""
from __future__ import annotations

import math
import os
import shutil
import sys

from autopilot.paths import Paths, scan_docs
from autopilot.stages import Ctx, StageResult
from autopilot.state import atomic_write_json

MIN_PYTHON = (3, 11)


def strip_env(env: dict, suffixes: list[str], names: list[str]) -> dict:
    """子に渡す環境変数から、名前が suffixes で終わるもの・names のものを外す。"""
    drop_names = {n.upper() for n in names}
    return {k: v for k, v in env.items()
            if not any(k.upper().endswith(s.upper()) for s in suffixes) and k.upper() not in drop_names}


def free_gb(path) -> float:
    p = os.fspath(path)
    while not os.path.exists(p) and os.path.dirname(p) not in ("", p):
        p = os.path.dirname(p)
    return shutil.disk_usage(p).free / (1024 ** 3)


def find_claude() -> str | None:
    exe = os.environ.get("RAGKIT_CLAUDE_EXE")
    if exe:
        return exe if (os.path.exists(exe) or shutil.which(exe)) else None
    return shutil.which("claude")


def estimate(config: dict, n_docs: int) -> dict:
    """呼び出しの回数と時間の見立て〔推定〕。DESIGN 10章の標準の規模（dev 60・held-out 30）からの比例。"""
    q = config["questions"]
    dev, ho = q["dev"], q["heldout"]
    rep = config["eval"]["repeats"]
    conc = max(1, config["llm"]["concurrency"])
    per_q = (dev + ho) / 90
    stages = {
        "S2": n_docs + 3,
        "S3": math.ceil(286 * per_q),
        "S4": 2,
        "S5": math.ceil(390 * dev / 60),
        "S6": math.ceil(720 * dev * rep / (60 * 3) + 120 * ho / 30),
    }
    total = sum(stages.values())
    hours = round(total * 12 / conc / 3600, 1)   # 1呼び出し 約 12秒〔推定〕
    return {"n_docs": n_docs, "calls_by_stage": stages, "calls_s0_s6": total, "hours_s0_s6": hours,
            "profile": config["profile"], "note": "推定（標準の規模からの比例）。枠の実数は未確認"}


def scan(config: dict, paths: Paths) -> tuple[list, list]:
    return scan_docs(paths.docs_dir(config), config["safety"]["deny_globs"])


def check(config: dict, paths: Paths, llm=None) -> tuple[list[str], dict]:
    """(足りないものの一覧, 見積もり)。副作用: excluded.json・plan.json を書く。"""
    problems: list[str] = []
    if sys.version_info < MIN_PYTHON:
        problems.append(f"Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} 以上が要ります（今は {sys.version_info.major}.{sys.version_info.minor}）")
    if not find_claude():
        problems.append("`claude` が見つかりません（Claude Code を入れて、ログインしてください）")
    llm_cfg = config["llm"]
    probe = {"FOO_API_KEY": "x", "ANTHROPIC_API_KEY": "x", **{n: "x" for n in llm_cfg["drop_env_names"]}}
    if strip_env(probe, llm_cfg["drop_env_suffixes"], llm_cfg["drop_env_names"]):
        problems.append("子の環境から鍵を外せません（llm.drop_env_suffixes を確かめてください）")
    if not config["consent"]["send_to_claude"]:
        problems.append("consent.send_to_claude が false です。資料の文が Claude（Anthropic）に送られることに同意するなら true にしてください")
    docs_root = paths.docs_dir(config)
    keep, drop = scan(config, paths)
    excluded = [{"path": p.relative_to(docs_root).as_posix(), "reason": "deny_globs"} for p in drop]
    paths.ap.mkdir(parents=True, exist_ok=True)
    atomic_write_json(paths.excluded_file, excluded)
    if not keep:
        problems.append(f"資料がありません（{config['docs_dir']} に .pdf .md .markdown .txt を置いてください）")
    need = config["preflight"]["min_free_gb"]
    free = free_gb(paths.root)
    if free < need:
        problems.append(f"ディスクの空きが足りません（{free:.1f}GB < {need}GB）")
    plan = estimate(config, len(keep))
    plan["excluded"] = len(excluded)
    plan["free_gb"] = round(free, 1)
    if not problems and llm is not None:   # (9) Haiku に 1回だけ話しかけて、サブスクで動くか確かめる
        r = llm.call("answerer", "つながるかの確認です。短く答えてください。", "OK と 1語だけ返してください。")
        if not (isinstance(r, dict) and r.get("ok")):
            kind = r.get("kind") if isinstance(r, dict) else "?"
            problems.append(f"claude に話しかけられません（{kind}）。ログインと枠を確かめてください")
    atomic_write_json(paths.plan_file, plan)
    return problems, plan


def run(ctx: Ctx) -> StageResult:
    problems, plan = check(ctx.config, ctx.paths, ctx.llm)
    if problems:
        for p in problems:
            ctx.log(f"× {p}")
        return StageResult("halt", {"problems": problems}, "\n".join(problems))
    excl = plan.get("excluded", 0)
    if excl:
        ctx.log(f"秘密らしい名前のファイル {excl} 件を外しました（中身は開いていません）。一覧: .autopilot/excluded.json")
    return StageResult("done", {"plan": str(ctx.paths.plan_file)}, f"S0 OK（資料 {plan['n_docs']} 件）")
