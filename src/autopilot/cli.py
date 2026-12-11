"""`ap` のコマンド: init・plan・run・resume・status・stop・quickstart（ask・report は名前で遅れて読む）。

終了コード: 0 = 正常 / 1 = 取りやめ・使い方の誤り / 2 = 準備が足りない・同意なし・段が止まった / 3 = 別の ap が動いている
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
import uuid
from pathlib import Path

from autopilot import state as st
from autopilot.config import ConfigError, load_config
from autopilot.events import EventLog
from autopilot.paths import Paths
from autopilot.stages import Ctx, StageResult, run_pipeline, run_stage

EXIT_OK, EXIT_NO, EXIT_BLOCKED, EXIT_BUSY = 0, 1, 2, 3


def _default_llm(config: dict, paths: Paths):
    """本物の LLMPool（T03）。import は使うときだけ。"""
    from autopilot.llm_pool import LLMPool
    return LLMPool(config, ledger_path=paths.calls_file)


def _consent(config: dict) -> bool:
    return bool(config["consent"]["send_to_claude"])


def _refuse_no_consent() -> int:
    print("同意がありません。autopilot.yaml の consent.send_to_claude を true にするまで始まりません。\n"
          "（資料の文・質問が Claude（Anthropic）に送られます。LLM は 1回も呼んでいません）", file=sys.stderr)
    return EXIT_BLOCKED


def _make_ctx(config: dict, paths: Paths, llm_factory) -> Ctx:
    events = EventLog(paths.events_file)

    def log(msg: str) -> None:
        print(msg)
        events.append(st.read_json(paths.state_file, {}).get("stage") or "-", "log", message=str(msg)[:200])

    return Ctx(config=config, paths=paths, state=st.State(paths.state_file), llm=llm_factory(config, paths), log=log)


# ---- コマンド ----
def cmd_init(args, paths: Paths) -> int:
    paths.ensure()
    (paths.root / "data" / "docs").mkdir(parents=True, exist_ok=True)
    paths.eval_dir.mkdir(exist_ok=True)
    if paths.config_file.exists():
        print(f"{paths.config_file.name} はすでにあります（上書きしません）")
        return EXIT_OK
    src = paths.example_config_file
    if not src.exists():
        src = Path(__file__).resolve().parents[2] / "autopilot.example.yaml"
    if not src.exists():
        print("autopilot.example.yaml が見つかりません", file=sys.stderr)
        return EXIT_NO
    paths.config_file.write_text(src.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    print(f"{paths.config_file.name} を作りました。資料を data/docs に置き、consent を決めてください")
    return EXIT_OK


def _print_plan(plan: dict) -> None:
    print(f"資料 {plan['n_docs']} 件（外した {plan.get('excluded', 0)} 件）・規模 {plan['profile']}")
    for s, n in plan["calls_by_stage"].items():
        print(f"  {s}: 約 {n} 回")
    print(f"S0〜S6 で約 {plan['calls_s0_s6']} 回・約 {plan['hours_s0_s6']} 時間〔推定〕")


def cmd_plan(args, paths: Paths) -> int:
    from autopilot import preflight
    config = load_config(paths.config_file)
    paths.ensure()
    problems, plan = preflight.check(config, paths, llm=None)   # LLM は呼ばない
    _print_plan(plan)
    for p in problems:
        print(f"× {p}")
    return EXIT_BLOCKED if problems else EXIT_OK


def _run_from(args, paths: Paths, llm_factory, resume: bool) -> int:
    config = load_config(paths.config_file)
    if not _consent(config):
        return _refuse_no_consent()
    paths.ensure()
    lock = st.ProcessLock(paths.lock_file, paths.pid_file)
    if not lock.acquire():
        print(f"別の ap が動いています（PID {lock.holder_pid()}）", file=sys.stderr)
        return EXIT_BUSY
    try:
        from autopilot import preflight
        _, plan = preflight.check(config, paths, llm=None)
        _print_plan(plan)
        from_stage = getattr(args, "from_stage", None)
        if not resume and not from_stage and not getattr(args, "yes", False):
            ans = input("この見積もりで始めますか? [y/N] ").strip().lower()
            if ans not in ("y", "yes", "はい"):
                print("取りやめました")
                return EXIT_NO
        st.clear_stop(paths)
        hashes = st.stage_hashes(paths, config)
        start = st.first_pending(paths, hashes) if resume else None
        if from_stage:
            from autopilot import stages as _stages
            names = [n for n, _ in _stages.STAGES]
            if from_stage not in names:
                print(f"--from の段名が違います: {from_stage}（{'・'.join(names)}）", file=sys.stderr)
                return EXIT_NO
            for n in names[:names.index(from_stage)]:
                if not st.is_done(paths, n, hashes[n]):
                    print(f"{from_stage} から始められません: 前の段 {n} が done ではありません。"
                          f"先に `run` か `resume` で {n} まで終わらせてください", file=sys.stderr)
                    return EXIT_BLOCKED
            start = from_stage
        if resume and start is None:
            print("全部の段が済んでいます")
            return EXIT_OK
        ctx = _make_ctx(config, paths, llm_factory)
        ctx.state.update(run_id=ctx.state.read().get("run_id") or uuid.uuid4().hex[:12])
        res = run_pipeline(ctx, hashes, start=start, events=EventLog(paths.events_file))
        print(f"{res['status']}: {res['stage']} {res['message']}")
        return EXIT_OK if res["status"] in ("done", "stopped") else EXIT_BLOCKED
    finally:
        lock.release()


def cmd_status(args, paths: Paths) -> int:
    s = st.State(paths.state_file).read()
    n_calls = 0
    if paths.calls_file.exists():
        n_calls = sum(1 for x in paths.calls_file.read_text(encoding="utf-8").splitlines() if x.strip())
    kept = reverted = 0
    best = None
    cyc = paths.ap / "cycles.jsonl"
    if cyc.exists():
        for line in cyc.read_text(encoding="utf-8").splitlines():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            kept += r.get("decision") in ("kept", "restrategy_kept")
            reverted += r.get("decision") in ("reverted", "restrategy_reverted", "violation", "error")
            best = r.get("dev_after", best)
    print(f"段: {s.get('stage')}（{s.get('status')}）  周: {s.get('cycle_no')}  最良の点: {best}  "
          f"残した: {kept}  戻した: {reverted}  呼び出し: {n_calls}  更新: {s.get('updated_at')}")
    return EXIT_OK


def cmd_stop(args, paths: Paths) -> int:
    st.request_stop(paths)
    print("STOP の合図を置きました。今の 1手が終わったら止まります")
    return EXIT_OK


def _lazy_module(mod_name: str, what: str):
    try:
        return importlib.import_module(mod_name)
    except ModuleNotFoundError as e:
        if e.name == mod_name:
            print(f"{what} は未実装です（{mod_name}）", file=sys.stderr)
            return None
        raise


def _delegate(mod_name: str, what: str, args, paths: Paths, llm_factory, need_consent: bool) -> int:
    mod = _lazy_module(mod_name, what)
    if mod is None:
        return EXIT_BLOCKED
    config = load_config(paths.config_file)
    if need_consent and not _consent(config):
        return _refuse_no_consent()
    ctx = _make_ctx(config, paths, llm_factory)
    rc = mod.main(ctx, list(getattr(args, "rest", []) or []))
    return EXIT_OK if rc is None else int(rc)


def cmd_quickstart(args, paths: Paths, llm_factory) -> int:
    """S0 + S1 + rag-kit の既定のチャンクで取り込み → ask。LLM の解析なし。"""
    config = load_config(paths.config_file)
    if not _consent(config):
        return _refuse_no_consent()
    paths.ensure()
    lock = st.ProcessLock(paths.lock_file, paths.pid_file)
    if not lock.acquire():
        print("別の ap が動いています", file=sys.stderr)
        return EXIT_BUSY
    try:
        ctx = _make_ctx(config, paths, llm_factory)
        for name in ("S0", "S1"):
            res: StageResult = run_stage(name, ctx)
            if res.status == "halt":
                print(f"{name}: {res.message}", file=sys.stderr)
                return EXIT_BLOCKED
        mod = _lazy_module("autopilot.ask", "ask")
        if mod is None:
            return EXIT_BLOCKED
        try:   # LLM の解析なし: 既定のチャンクで取り込む（DB は .autopilot/db_cache・ask がそこを読む）
            from autopilot.baseline import ensure_db
            ensure_db(ctx)
        except Exception as e:  # noqa: BLE001
            print(f"取り込みに失敗: {type(e).__name__}: {e}", file=sys.stderr)
            return EXIT_BLOCKED
        rc = mod.main(ctx, ["--quick"] + list(getattr(args, "rest", []) or []))
        return EXIT_OK if rc is None else int(rc)
    finally:
        lock.release()


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="ap", description="rag-autopilot")
    ap.add_argument("--root", default=".", help="リポジトリの根（既定: 今のフォルダ）")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="フォルダと autopilot.yaml を作る")
    sub.add_parser("plan", help="見積もりだけ出す（LLM は呼ばない）")
    r = sub.add_parser("run", help="最初から回す")
    r.add_argument("--yes", "-y", action="store_true", help="見積もりの確認を省く")
    r.add_argument("--from", dest="from_stage", metavar="STAGE", help="この段（例 S7）から回す。前の段が done であること")
    sub.add_parser("resume", help="done が無い最初の段から続ける")
    sub.add_parser("status", help="段・周・最良の点・呼び出しの数")
    sub.add_parser("stop", help="今の 1手が終わったら止まる")
    for name in ("quickstart", "ask", "report"):
        q = sub.add_parser(name)
        q.add_argument("rest", nargs=argparse.REMAINDER)
    pc_help = {"pc-scan": "PC を読むだけで目録・下見を作る(LLM なし)", "pc-build": "同意 2 の後、カード・芯・評価",
               "pc-ask": "PC の KB に質問する", "pc-verify": "PC のファイルが変わっていないかを確かめる",
               "pc-clean": "作業フォルダを消すかを聞く"}
    for name, h in pc_help.items():
        q = sub.add_parser(name, help=h, add_help=False)
        q.add_argument("rest", nargs=argparse.REMAINDER)
    return ap


def _split_pc(argv: list[str]):
    """pc-* のコマンドは、その後ろを丸ごと cli_pc に渡す(REMAINDER は先頭の --xxx を拾えないため)。"""
    from autopilot.cli_pc import PC_CMDS
    for i, a in enumerate(argv):
        if a in PC_CMDS:
            head = argparse.ArgumentParser(prog="ap", add_help=False)
            head.add_argument("--root", default=".")
            h, unknown = head.parse_known_args(argv[:i])
            if unknown:
                return None
            return a, argv[i + 1:], h.root
    return None


def main(argv=None, *, llm_factory=None, pc_llm_factory=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    pc = _split_pc(argv)
    if pc:   # PC の KB(docs/PC_KB_DESIGN.md)。作業フォルダは --root(既定は LOCALAPPDATA)
        from autopilot import cli_pc
        return cli_pc.main(pc[0], pc[1], pc[2], llm_factory=pc_llm_factory)
    args = build_parser().parse_args(argv)
    paths = Paths(args.root)
    llm_factory = llm_factory or _default_llm
    try:
        if args.cmd == "init":
            return cmd_init(args, paths)
        if args.cmd == "plan":
            return cmd_plan(args, paths)
        if args.cmd == "run":
            return _run_from(args, paths, llm_factory, resume=False)
        if args.cmd == "resume":
            return _run_from(args, paths, llm_factory, resume=True)
        if args.cmd == "status":
            return cmd_status(args, paths)
        if args.cmd == "stop":
            return cmd_stop(args, paths)
        if args.cmd == "quickstart":
            return cmd_quickstart(args, paths, llm_factory)
        if args.cmd == "ask":
            return _delegate("autopilot.ask", "ask", args, paths, llm_factory, need_consent=True)
        if args.cmd == "report":
            return _delegate("autopilot.final_report", "report", args, paths, llm_factory, need_consent=False)
    except ConfigError as e:
        print(f"設定の誤り: {e}", file=sys.stderr)
        return EXIT_BLOCKED
    return EXIT_NO


if __name__ == "__main__":
    sys.exit(main())
