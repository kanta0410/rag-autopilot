"""`ap pc-scan / pc-build / pc-ask / pc-verify / pc-clean`(docs/PC_KB_DESIGN.md 6章)。

作業フォルダは `ap --root <作業>`。--root を付けなければ `%LOCALAPPDATA%\\pc-kb\\default`(環境変数 PC_KB_WORK で変えられる)。
LLM は pc-build と pc-ask だけ。どちらも LLMPool(道具なし・_API_KEY を外す)で、同意 2 が無ければ 1 回も呼ばない。
終了コード: 0 = 正常 / 1 = 取りやめ・使い方 / 2 = 準備が足りない・同意なし・止まった / 3 = 別の ap が動いている
"""
from __future__ import annotations

import argparse
import copy
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
PC_CMDS = ("pc-scan", "pc-build", "pc-ask", "pc-verify", "pc-clean")


def work_root_from(root_arg: str | None, env=None) -> Path:
    from autopilot.pc.pipeline_pc import default_work_root
    env = os.environ if env is None else env
    if root_arg and root_arg != ".":
        return Path(root_arg).absolute()
    if env.get("PC_KB_WORK"):
        return Path(env["PC_KB_WORK"]).absolute()
    return default_work_root(env)


def llm_config(pc_cfg: dict) -> dict:
    """config.DEFAULTS(役とモデル・llm の決まり)に、pc-kb.yaml の llm・models を重ねる。"""
    from autopilot.config import DEFAULTS, _merge
    cfg = copy.deepcopy(DEFAULTS)
    over = {k: pc_cfg[k] for k in ("llm", "models") if isinstance(pc_cfg.get(k), dict)}
    return _merge(cfg, over)


def default_pc_llm(pc_cfg: dict, work_root: Path):
    from autopilot.llm_pool import LLMPool
    return LLMPool(llm_config(pc_cfg), ledger_path=work_root / ".autopilot" / "calls.jsonl")


def _parser(cmd: str) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=f"ap {cmd}")
    if cmd == "pc-scan":
        p.add_argument("--add", action="append", default=[], help="足すフォルダ")
        p.add_argument("--drop", action="append", default=[], help="外すフォルダ")
        p.add_argument("--kb", "--out", dest="kb", help="KB の置き場(既定: ドキュメント\\my-kb)")
        p.add_argument("--profile", choices=("quick", "full"))
        p.add_argument("--include-review", action="append", default=[], help="要確認の束から入れるファイル")
    elif cmd == "pc-build":
        p.add_argument("--profile", choices=("quick", "full"))
        p.add_argument("--resume", action="store_true", help="続きから(済みの段と作ったカードは使い回す)")
        p.add_argument("--max-calls", type=int)
        p.add_argument("--max-minutes", type=float)
        p.add_argument("--question", action="append", default=[], help="本人の評価の問い(3 問まで)")
        p.add_argument("--yes", "-y", action="store_true", help="pc では効かない(同意は飛ばせない)")
    elif cmd == "pc-ask":
        p.add_argument("question", nargs="*")
    return p


def main(cmd: str, rest: list[str], root_arg: str | None, llm_factory=None, ask=input, out=print,
         env=None, known=None, gdrive_roots=None, today=None) -> int:
    from autopilot import state as st
    from autopilot.pc import pipeline_pc as pp
    args = _parser(cmd).parse_args(list(rest or []))
    work = work_root_from(root_arg, env)
    try:
        ctx = pp.open_ctx(work, REPO_ROOT, kb_root=getattr(args, "kb", None), ask=ask, out=out,
                          known=known, env=env, gdrive_roots=gdrive_roots, today=today)
    except ValueError as e:
        out(f"× {e}")
        return 2
    lock = st.ProcessLock(work / ".autopilot" / "lock", work / ".autopilot" / "lock.pid")
    (work / ".autopilot").mkdir(parents=True, exist_ok=True)
    if not lock.acquire():
        out("別の ap が動いています")
        return 3
    try:
        if cmd == "pc-scan":
            return pp.scan(ctx, add=args.add, drop=args.drop, profile=args.profile,
                           include_review=tuple(args.include_review))
        if cmd == "pc-verify":
            return pp.verify(ctx)
        if cmd == "pc-clean":
            lock.release()
            return pp.clean(ctx)
        factory = llm_factory or default_pc_llm
        if cmd == "pc-build":
            if args.yes:
                out("(--yes は pc の同意には効きません)")
            return pp.build(ctx, factory(ctx.cfg, work), profile=args.profile, max_calls=args.max_calls,
                            max_minutes=args.max_minutes, user_questions=args.question[:3], yes=args.yes)
        if cmd == "pc-ask":
            from autopilot.pc import ask_pc, consent
            if not consent.consent2_valid(ctx.sink, ctx.work_root, ctx.cfg):
                out("同意がありません(pc-build の はい の後に使えます)。LLM は呼んでいません")
                return 2
            return ask_pc.main(ctx.work_root, list(args.question), factory(ctx.cfg, work))
    finally:
        try:
            lock.release()
        except Exception:  # noqa: BLE001
            pass
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:], None))
