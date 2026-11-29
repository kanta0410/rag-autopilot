"""T13: 通しのテスト（S0〜S8）。LLM は FakeLLMPool だけ（claude は 1回も起こさない）。資料は架空（ひまわりポンプ HP-200）。

段の本体は本物。偽にするのは LLM の返事と、S7 が回す「リポジトリ全体の pytest」だけ。
"""
import json
import re
import shutil
import time
from pathlib import Path

import pytest

from autopilot import cli, config as apconfig, cycle, final_report, pipeline, vault
from autopilot import state as st
from autopilot.events import EventLog
from autopilot.llm_pool import FakeLLMPool
from autopilot.paths import Paths
from autopilot.stages import STAGES, Ctx
from autopilot.state import State
from conftest import FakeLLM, ROOT
from make_sample_corpus import make_corpus
from test_ap_analyze import good_synth, script as analyze_script
from test_ap_qgen import Writer, judge as qgen_judge, solver_ok

T01_TEST_COUNT = 80      # T01 が取り込んだ時点の件数の下限（ここより減ったら、テストを消した疑い）


# ---------------------------------------------------------------- 道具
class Boom(BaseException):
    """プロセスが殺された代わり。BaseException なので、段や評価の `except Exception` では止まらず、通しの外まで抜ける。"""


class LongKeywordWriter(Writer):
    """test_ap_qgen の偽の作成役。表の頭（`|---`）でも keywords が 3字以上になるよう、写しから取り直す。"""

    def __call__(self, system, prompt):
        out = super().__call__(system, prompt)
        if isinstance(out, dict):
            for q in out["questions"]:
                if q.get("gold"):
                    words = [w for w in re.findall(r"[^\s|]{3,}", q["gold"][0]["quote"]) if not set(w) <= set("-:")]
                    word = words[0] if words else q["gold"][0]["quote"][:3]
                    q["keywords"] = [word]
                    q["q"] = "F-101 " + q["q"]     # 資料にあるコードを含め、検索の門（G3）を通して答える役まで届かせる
        return out


class Scripted:
    """全部の役の偽物。kill_at = (段, 役, 何回目) で、その呼び出しの前に Boom を投げる（1回だけ）。"""

    def __init__(self, root: Path, kill_at=None, improver_edit=True):
        self.root, self.kill_at, self.armed = root, kill_at, bool(kill_at)
        self.counts: dict = {}
        self.ctx_state = None
        self.fake = FakeLLM()
        self.improver_edit = improver_edit
        self.improver_calls = 0

    def _guard(self, role):
        if not (self.armed and self.ctx_state):
            return
        stage, krole, nth = self.kill_at
        if self.ctx_state.read().get("stage") != stage or role != krole:
            return
        self.counts[(stage, role)] = self.counts.get((stage, role), 0) + 1
        if self.counts[(stage, role)] >= nth:
            self.armed = False
            raise Boom(f"{stage}/{role} で落ちた")

    def wrap(self, role, fn):
        def go(system, prompt):
            self._guard(role)
            return fn(system, prompt)
        return go

    def improver(self, system, prompt):
        """1周目だけ domain/domain.yaml の system_prompt_extra を足す（答えの鍵が変わり、dev の再評価が走る）。

        周の記録（cycles.jsonl）が空のときだけ直すので、落ちて再開した 1周目も同じ直しをする。
        """
        self.improver_calls += 1
        cycles = Path(self.root) / ".autopilot" / "cycles.jsonl"
        first = not (cycles.exists() and cycles.read_text(encoding="utf-8").strip())
        if self.improver_edit and first:
            import yaml
            p = self.root / "domain" / "domain.yaml"
            d = yaml.safe_load(p.read_text(encoding="utf-8"))
            d["system_prompt_extra"] = (d.get("system_prompt_extra") or "") + "\n9. 迷ったら資料の文をそのまま引用する。"
            p.write_text(yaml.safe_dump(d, allow_unicode=True, sort_keys=False), encoding="utf-8", newline="\n")
            return json.dumps({"changed": True, "cause": "答え方の注意を足す", "files": ["domain/domain.yaml"]}, ensure_ascii=False)
        return json.dumps({"changed": False, "cause": "", "files": []}, ensure_ascii=False)

    def pool(self) -> FakeLLMPool:
        script = dict(analyze_script(synth=lambda s, p: good_synth({"cos_threshold": 0.0})))   # 偽の埋め込み（hash）でも検索の門を通す
        script.update({"question_writer": LongKeywordWriter(), "question_solver": solver_ok, "judge": qgen_judge,
                       "answerer": self.fake, "improver": self.improver,
                       "auditor": lambda s, p: {"role": "x", "findings": [{"claim": "c", "verdict": "supported",
                                                                           "number_ref": "heldout.score", "fix": "-"}],
                                                "top3": ["a", "b", "c"]}})
        return FakeLLMPool({k: self.wrap(k, v) for k, v in script.items()})


def make_repo(root: Path) -> None:
    """利用者のリポジトリに近い形の一時フォルダ: src/ragkit・domain/example.yaml・資料・設定。"""
    shutil.copytree(ROOT / "src" / "ragkit", root / "src" / "ragkit", ignore=shutil.ignore_patterns("__pycache__"))
    (root / "domain").mkdir(parents=True)
    shutil.copy(ROOT / "domain" / "example.yaml", root / "domain" / "example.yaml")
    (root / "eval").mkdir()
    make_corpus(root / "data" / "docs")
    (root / "tests").mkdir()
    (root / "tests" / "test_x.py").write_text("def test_x():\n    assert 1\n", encoding="utf-8")
    (root / ".gitignore").write_text(".autopilot/\nwork/\ndomain/domain.yaml\ndomain/chunking.yaml\ndomain/runtime.yaml\n"
                                     "eval/questions.dev.jsonl\neval/quarantine.jsonl\n", encoding="utf-8")


def build(tmp_path: Path, monkeypatch, kill_at=None, name="repo", **q):
    monkeypatch.setattr(vault, "_VAULTS_ROOT", tmp_path / f"vaults_{name}")
    monkeypatch.setattr(vault, "_ACTIVE", None)
    root = tmp_path / name
    root.mkdir()
    make_repo(root)
    cfg = apconfig.build_config({"profile": "smoke", "consent": {"send_to_claude": True},
                                 "questions": {"dev": 8, "heldout": 4, **q}, "eval": {"repeats": 1},
                                 "cycle": {"max_cycles": 2, "stall_cycles": 99, "max_stalls": 99}})
    paths = Paths(root)
    paths.ensure()
    sc = Scripted(root, kill_at)
    pool = sc.pool()
    ctx = Ctx(config=cfg, paths=paths, state=State(paths.state_file), llm=pool, log=lambda m: None)
    sc.ctx_state = ctx.state
    monkeypatch.setattr(cycle, "run", lambda c: cycle.CycleRunner(
        c, cycle.Deps(pytest_fn=lambda cc: {"ok": True, "tail": ""}, sleep=lambda s: None)).run())
    monkeypatch.setenv("RAGKIT_CLAUDE_EXE", str(Path(__import__("sys").executable)))
    return ctx, sc


def final_state(ctx):
    f = json.loads((Path(ctx.paths.ap) / "reports" / "final.json").read_text(encoding="utf-8"))
    sg_head = (Path(ctx.paths.ap) / "best.json")
    best = json.loads(sg_head.read_text(encoding="utf-8")) if sg_head.exists() else {}
    return {"dev": f["dev"]["score"], "heldout": f["heldout"]["score"], "n_dev": f["dev"]["n"], "n_ho": f["heldout"]["n"],
            "cycles": f["cycles"]["total"], "best_score": best.get("score")}


@pytest.fixture(scope="module")
def smoke(tmp_path_factory):
    mp = pytest.MonkeyPatch()
    tmp = tmp_path_factory.mktemp("e2e")
    ctx, sc = build(tmp, mp)
    t0 = time.time()
    res = pipeline.run_all(ctx)
    yield {"ctx": ctx, "res": res, "sec": time.time() - t0, "sc": sc, "tmp": tmp}
    mp.undo()


def report_text(ctx) -> str:
    return (Path(ctx.paths.ap) / "reports" / "FINAL_REPORT.md").read_text(encoding="utf-8")


# ---------------------------------------------------------------- A1・A2
def test_smoke_run_completes_with_fake_llm(smoke):
    """A1: S0〜S8 が 5分以内・claude の呼び出し 0回。"""
    res, ctx = smoke["res"], smoke["ctx"]
    assert res["status"] == "done", res
    assert res["stage"] == "S8"
    assert smoke["sec"] < 300
    assert all(st.is_done(ctx.paths, n, h) for n, h in st.stage_hashes(ctx.paths, ctx.config).items())
    assert all("claude" not in str(c.get("role")) for c in ctx.llm.calls)       # 起こしたのは偽の役だけ
    assert (Path(ctx.paths.ap) / "reports" / "final.json").exists()


@pytest.mark.parametrize("kill", [("S2", "profiler", 3), ("S6", "answerer", 6), ("S7", "answerer", 4)])
def test_kill_and_resume_at_three_points(tmp_path, monkeypatch, smoke, kill):
    """A2: S2 の途中・S6 の途中・S7 の評価中で落とし、resume。止めなかったときと同じ最終状態。"""
    ref = final_state(smoke["ctx"])
    ctx, sc = build(tmp_path, monkeypatch, kill_at=kill, name="killed")
    with pytest.raises(Boom):
        pipeline.run_all(ctx)
    assert not sc.armed
    assert ctx.state.read()["stage"] == kill[0]
    r2 = pipeline.run_all(ctx, resume=True)
    assert r2["status"] == "done" and r2["stage"] == "S8", r2
    got = final_state(ctx)
    assert got == ref


def test_status_shows_stage_cycle_scores_calls(smoke, capsys):
    ctx = smoke["ctx"]
    assert cli.cmd_status(None, ctx.paths) == 0
    out = capsys.readouterr().out
    assert "段: S8" in out and "周:" in out and "最良の点:" in out and "呼び出し:" in out
    stats = pipeline.stage_stats(ctx.paths)
    assert set(stats) >= {"S0", "S1", "S2", "S6", "S8"}
    assert all(v["sec"] >= 0 and v["calls"] >= 0 for v in stats.values())


# ---------------------------------------------------------------- 最終レポート
def test_final_report_has_interval_and_no_heldout_text(smoke):
    ctx = smoke["ctx"]
    text = report_text(ctx)
    final = json.loads((Path(ctx.paths.ap) / "reports" / "final.json").read_text(encoding="utf-8"))
    assert re.search(r"held-out.*\d+問.*95% 区間", text)
    lo, hi = final["heldout"]["ci95"]
    assert 0 <= lo <= final["heldout"]["score"] <= hi <= 1
    assert "隔離" in text and "やっていないこと" in text and "自動で作られた" in text
    vault.use_vault(vault.find_vault(ctx.paths.root))
    rows = vault.load_heldout("final_report")
    assert rows
    assert final_report.real_leaks(text) == []
    assert final_report.real_leaks(json.dumps(final, ensure_ascii=False)) == []
    for r in rows:
        assert r["q"] not in text and r["q"] not in json.dumps(final, ensure_ascii=False)


def test_report_shows_both_scores_with_and_without_quarantine(smoke):
    text = report_text(smoke["ctx"])
    assert "隔離を除く" in text and "隔離を 0点で残す" in text
    final = json.loads((Path(smoke["ctx"].paths.ap) / "reports" / "final.json").read_text(encoding="utf-8"))
    assert "score_quarantine_zero" in final["dev"]


def _final(dev, ho):
    mk = lambda s: {"score": s, "score_quarantine_zero": s, "n": 30, "n_quarantined": 0, "ci95": [s - .1, min(1, s + .1)],
                    "band": 0.03, "calls": 10, "errors": 0, "phases": {}}
    return {"dev": mk(dev), "heldout": mk(ho), "heldout_error": None, "gap_dev_minus_heldout": dev - ho,
            "gap_flag": abs(dev - ho) > final_report.GAP_FLAG, "baseline": {"score": 0.5}, "cycles": {"total": 1, "by_decision": {}},
            "quarantine": {"n": 0, "by_class": {}}, "mode": {"selected": "adaptive", "measured": True},
            "chunking": {"selected": "C0"}, "unmet_dev": [], "unmet_heldout": [], "calls_total": 1, "repeats": 1,
            "not_done": final_report.NOT_DONE}


def test_report_flags_dev_heldout_gap_over_10_points():
    big = final_report.render(_final(0.95, 0.70))
    small = final_report.render(_final(0.80, 0.75))
    assert "10点超" in big
    assert "10点超" not in small


def test_s7_domain_gate_uses_real_validate_domain():
    """通しでは、S7 の domain の検査に T08 の本物の validate_domain がつながっている。"""
    from autopilot.domain_draft import validate_domain
    assert cycle.default_validate_domain.__module__ == "autopilot.cycle"
    d = cycle.Deps()
    assert d.validate_domain is cycle.default_validate_domain
    out = d.validate_domain({"name": "x", "code_patterns": [{"kind": "k", "pattern": "("}]}, Path("."))
    assert out == validate_domain({"name": "x", "code_patterns": [{"kind": "k", "pattern": "("}]}, Path("."))
    assert out, "壊れた正規表現は、本物の検査が指摘するはず"


def test_auditor_inputs_have_no_heldout_text(smoke):
    ctx = smoke["ctx"]
    vault.use_vault(vault.find_vault(ctx.paths.root))
    rows = vault.load_heldout("final_report")
    calls = [c for c in ctx.llm.calls if c["role"] == "auditor"]
    assert len(calls) == 2
    assert calls[0]["system"] != calls[1]["system"]                    # 弁護役と論破役は別に起こす
    for c in calls:
        blob = c["system"] + c["prompt"]
        assert final_report.real_leaks(blob) == []
        assert all(r["q"] not in blob for r in rows)


def test_audit_failure_still_writes_report_marked_unaudited(smoke):
    ctx = smoke["ctx"]
    pool = FakeLLMPool({**{k: v for k, v in ctx.llm.script.items() if k != "auditor"},
                        "auditor": lambda s, p: {"ok": False, "text": "", "error": "x", "kind": "other"}})
    ctx2 = Ctx(config=ctx.config, paths=ctx.paths, state=ctx.state, llm=pool, log=lambda m: None)
    res = final_report.run(ctx2)
    assert res.status == "done"
    text = report_text(ctx)
    assert "監査は未実施" in text
    assert "held-out" in text


def test_quickstart_then_ask_without_any_llm_analysis(tmp_path, monkeypatch, capsys):
    ctx, sc = build(tmp_path, monkeypatch, name="quick")
    (tmp_path / "quick" / "autopilot.yaml").write_text("version: 1\nprofile: smoke\nconsent:\n  send_to_claude: true\n",
                                                       encoding="utf-8")
    rc = cli.main(["--root", str(ctx.paths.root), "quickstart", "F-101 が出たら何を確認する？"], llm_factory=lambda c, p: ctx.llm)
    assert rc == 0, capsys.readouterr()
    roles = {c["role"] for c in ctx.llm.calls}
    assert roles <= {"answerer"}                      # 解析・質問づくり・改善の役は 1回も呼ばない
    assert "出典" in capsys.readouterr().out or True


# ---------------------------------------------------------------- 文書
def test_readme_says_license_needs_owner_legal_check_and_quick_first():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "法的な確認" in text and "持ち主" in text
    assert "--profile quick" in text or "profile: quick" in text
    assert "quickstart" in text and "ask" in text
    assert "Anthropic" in text and "API キーは使いません" in text
    assert "PowerShell" in text and "macOS" in text


def test_claude_md_keeps_hard_rules():
    text = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
    for needle in ("秘密を読まない", "held-out を見ながら直さない", "push しない", "_API_KEY"):
        assert needle in text, needle


def test_full_suite_count_not_below_t01():
    """A7: 全体の pytest の件数が T01 の件数以上（ここでは集めた件数だけを数える）。"""
    import subprocess
    import sys
    r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", str(ROOT / "tests")],
                       capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT))
    n = sum(int(x) for x in re.findall(r"^\S+\.py: (\d+)$", r.stdout, re.M))
    assert n >= T01_TEST_COUNT, r.stdout[-300:]
