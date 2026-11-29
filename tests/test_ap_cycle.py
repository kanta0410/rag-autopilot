"""T11: 改善サイクル S6・S7・影の git・漏れの見張り・書いたコードの検査・診断役。

claude も API も呼ばない（FakeLLMPool・偽の評価・偽の pytest・偽の段）。git は一時リポジトリの中だけ。
一時リポジトリは本物の形（src/ragkit・src/autopilot・eval・tests・domain）で、`domain/domain.yaml` は利用者の .gitignore で無視する。
"""
import hashlib
import json
import random
import subprocess
import time
from pathlib import Path

import pytest

import noise
from autopilot import baseline as bl
from autopilot import code_lint, cycle, doctor, leak_check, shadow_git, vault
from autopilot import paths as appaths
from autopilot.config import build_config
from autopilot.cycle import CycleRunner, Deps
from autopilot.llm_pool import FakeLLMPool, RateLimitGiveUp
from autopilot.paths import Paths
from autopilot.stages import Ctx, StageResult
from autopilot.state import State

N_DEV = 60
NO_CHANGE = json.dumps({"changed": False, "cause": "見つからない", "reason": "直す所が無い"}, ensure_ascii=False)


# ---------------------------------------------------------------- 一時リポジトリ
def write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode("utf-8"))


def dev_rows(n: int = N_DEV) -> list[dict]:
    rows = []
    for i in range(n):
        rows.append({"id": f"D{i:03d}", "q": f"機種番号 {i:03d} の保守点検の周期を教えてください", "answer": f"保守点検の周期は {i + 3} か月ごとです",
                     "keywords": [str(i + 3)], "expect_refuse": i < 5,
                     "gold": [{"doc": "guide", "quote": f"保守点検は {i + 3} か月ごとに行う（機種 {i:03d}）"}]})
    return rows


def make_repo(root: Path) -> None:
    write(root / "src/ragkit/__init__.py", "")
    write(root / "src/ragkit/core.py", "def f(x):\n    return x + 1\n")
    write(root / "src/ragkit/search.py", "def g(x):\n    return x\n")
    write(root / "src/ragkit/extra1.py", "A = 1\n")
    write(root / "src/ragkit/extra2.py", "B = 2\n")
    write(root / "src/ragkit/extra3.py", "C = 3\n")
    write(root / "src/ragkit/extra4.py", "D = 4\n")
    write(root / "src/ragkit/llm.py", "# llm\n")
    write(root / "src/ragkit/loader.py", "# loader\n")
    write(root / "src/autopilot/stub.py", "# stub\n")
    write(root / "eval/scoring.py", "def score():\n    return 1\n")
    write(root / "eval/questions.dev.jsonl", "\n".join(json.dumps(r, ensure_ascii=False) for r in dev_rows()) + "\n")
    write(root / "tests/test_core.py", "def test_f():\n    assert 1\n\n\ndef test_g():\n    assert 1\n")
    write(root / "tests/test_ap_keep.py", "def test_keep():\n    assert 1\n")
    write(root / "domain/example.yaml", "name: example\nsystem_prompt_extra: ''\n")
    write(root / "domain/domain.yaml", "name: mine\naliases: []\nsystem_prompt_extra: ''\n")
    write(root / "domain/chunking.yaml", "version: 1\n")
    write(root / "domain/runtime.yaml", "mode: adaptive\nanswer_model: haiku\n")
    write(root / ".gitignore", ".autopilot/\nwork/\ndomain/domain.yaml\ndomain/chunking.yaml\ndomain/runtime.yaml\neval/questions.dev.jsonl\n")


def make_ctx(root: Path, script: dict | None = None, **cycle_cfg):
    cfg = build_config({"cycle": {"stall_cycles": 99, "max_cycles": 6, **cycle_cfg}})
    paths = Paths(root)
    paths.ensure()
    return Ctx(config=cfg, paths=paths, state=State(paths.state_file), llm=FakeLLMPool(script or {}), log=lambda m: None)


def mk_ev(score=0.80, band=0.03, n=N_DEV, refuse_ok_points=None, faithful=0.97, errors=0, calls=None, changed=("D010",),
          qzero=None, nq=0, pq=None, repeats=3):
    calls = 2 * max(1, len(changed)) * repeats if calls is None else calls
    pq = pq or {f"D{i:03d}": [score] * repeats for i in range(n)}
    if refuse_ok_points is not None:
        for i, p in enumerate(refuse_ok_points):
            pq[f"D{i:03d}"] = [p] * repeats
    return {"score": score, "n": len(pq), "per_question": pq, "calls": calls, "changed_ids": list(changed), "band": band,
            "score_quarantine_zero": score if qzero is None else qzero, "n_quarantined": nq, "errors": errors,
            "error_rate": errors / max(1, len(pq) * repeats), "mode": "adaptive",
            "phases": {"ingest": {"integrity": 0.99}, "retrieval": {"recall@10": 0.95, "recall@5": 0.9},
                       "switch": {"recall": 0.7},
                       "answer": {"judge_score": 0.9, "faithful": faithful, "refuse_judge": 0.95}}}


class Harness:
    """改善サイクルを回す一式。evals は評価の返り値の順番（尽きたら基準と同じ点）。"""

    def __init__(self, tmp_path: Path, script=None, evals=None, pytests=None, stages=None, base_score=0.80, **cycle_cfg):
        self.root = tmp_path / "repo"
        make_repo(self.root)
        self.ctx = make_ctx(self.root, script, **cycle_cfg)
        self.ctx.llm.script.setdefault("improver", improver())
        self.evals = list(evals or [])
        self.pytests = list(pytests or [])
        self.eval_calls: list[dict] = []
        self.pytest_calls = 0
        self.heldout_calls: list[int] = []
        self.stage_calls: list[str] = []
        self.stages = stages or {}
        self.validate_calls: list = []
        self.validate_result: list = []
        self.base_score = base_score
        self.deps = Deps(pytest_fn=self._pytest, ingest_fn=lambda ctx: self.root / ".autopilot" / "x.db", evaluate_fn=self._eval,
                         heldout_fn=lambda ctx, db, n: self.heldout_calls.append(n), validate_domain=self._validate,
                         validate_policy=lambda d: [], run_stage_fn=self._stage, search_fn=lambda ctx, db, q: [],
                         details_fn=self._details, rejudge_fn=lambda ctx, ids: None, sleep=lambda s: None)
        self.context_text = ""
        self.setup_baseline()

    def _validate(self, d, blocks_dir):
        self.validate_calls.append(d)
        return self.validate_result

    def _details(self, ctx, db, ids, rows):
        return {q: {"system_answers": [], "gold_quotes": [], "context": self.context_text} for q in ids}

    def _pytest(self, ctx):
        self.pytest_calls += 1
        r = self.pytests.pop(0) if self.pytests else True
        return {"ok": r, "tail": "" if r else "FAILED tests/test_core.py::test_f - assert 0"}

    def _eval(self, ctx, split, repeats, only_changed=True, db_path=None, **kw):
        self.eval_calls.append({"split": split, "only_changed": only_changed})
        ev = self.evals.pop(0) if self.evals else mk_ev(self.base_score)
        ev = dict(ev)
        q = self.root / "eval" / "quarantine.jsonl"
        if q.exists():
            ids = {json.loads(x)["id"] for x in q.read_text(encoding="utf-8").splitlines() if x.strip()}
            pq = {k: v for k, v in ev["per_question"].items() if k not in ids}
            ev["per_question"] = pq
            ev["n"] = len(pq)
            ev["n_quarantined"] = len(ids)
        return ev

    def _stage(self, name, ctx):
        self.stage_calls.append(name)
        fn = self.stages.get(name)
        return fn(ctx) if fn else StageResult("done", {}, "")

    def setup_baseline(self) -> None:
        shadow_git.init(self.root, None)
        self.base_commit = shadow_git.commit("baseline")
        self.ctx.state.update(best_commit=self.base_commit)
        rec = bl.summarize(mk_ev(self.base_score, changed=[f"D{i:03d}" for i in range(N_DEV)]), dev_rows(), 3, True)
        (self.root / ".autopilot").mkdir(exist_ok=True)
        (self.root / ".autopilot" / "baseline.json").write_text(json.dumps(rec), encoding="utf-8")

    def run(self) -> StageResult:
        self.runner = CycleRunner(self.ctx, self.deps)
        return self.runner.run()

    def rows(self) -> list[dict]:
        p = self.root / ".autopilot" / "cycles.jsonl"
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def tree_ok(self) -> bool:
        sg = shadow_git.active()
        return sg.tree_hash() == sg.commit_tree_hash(self.runner.best_commit)


def improver(*edits):
    """edits: 1周ごとの関数 root -> info(dict)。尽きたら「変更なし」。"""
    queue = list(edits)

    def fn(system, prompt):
        e = queue.pop(0) if queue else None
        if e is None:
            return NO_CHANGE
        info = e()
        return json.dumps(info, ensure_ascii=False) if isinstance(info, dict) else (info or NO_CHANGE)
    fn.queue = queue
    return fn


def edit_file(h_root: Path, rel: str, text: str, cause="原因A"):
    def go():
        write(h_root / rel, text)
        return {"changed": True, "cause": cause, "files": [rel]}
    return go


@pytest.fixture(autouse=True)
def vault_env(tmp_path, monkeypatch):
    """利用者の本物の保管庫（~/.rag-autopilot）に触れない。テストごとに空の保管庫の置き場にする。"""
    monkeypatch.setattr(vault, "_VAULTS_ROOT", tmp_path / "vaults")
    monkeypatch.setattr(vault, "_ACTIVE", None)
    return tmp_path


# ================================================================ 影の git
def snapshot(root: Path) -> dict:
    out = {}
    for rel in shadow_git.active().scan():
        out[rel] = (root / rel).read_bytes()
    return out


def _random_mutation(root: Path, rng: random.Random) -> None:
    files = sorted(shadow_git.active().scan())
    for _ in range(rng.randint(3, 7)):
        op = rng.choice(["edit", "new", "delete", "rename", "new_ignored", "edit_ignored", "delete_ignored", "new_dir"])
        cur = sorted(shadow_git.active().scan())
        if op == "edit":
            f = rng.choice(cur)
            write(root / f, (root / f).read_text(encoding="utf-8") + f"\n# {rng.random()}\n")
        elif op == "new":
            write(root / f"src/ragkit/new_{rng.randint(0, 999)}.py", f"X = {rng.random()}\n")
        elif op == "delete" and len(cur) > 3:
            (root / rng.choice(cur)).unlink()
        elif op == "rename" and cur:
            f = rng.choice(cur)
            (root / f).rename(root / (f + f".renamed{rng.randint(0, 99)}"))
        elif op == "new_ignored":
            write(root / f"domain/extra_{rng.randint(0, 99)}.yaml", "k: v\n")        # 利用者の git では無視されない名前でも追う
            write(root / "domain/domain.yaml.bak", "backup\n")
        elif op == "edit_ignored":
            write(root / "domain/domain.yaml", f"name: changed{rng.random()}\n")
        elif op == "delete_ignored":
            (root / "domain/chunking.yaml").unlink(missing_ok=True)
        elif op == "new_dir":
            write(root / f"tests/sub{rng.randint(0, 9)}/deep/x_{rng.randint(0, 9)}.py", "Y = 1\n")


def test_revert_hash_equal_20_random_cases(tmp_path):
    root = tmp_path / "repo"
    make_repo(root)
    shadow_git.init(root, None)
    base = shadow_git.commit("baseline")
    base_hash = shadow_git.tree_hash()
    base_snap = snapshot(root)
    ok = 0
    for seed in range(20):
        rng = random.Random(seed)
        _random_mutation(root, rng)
        write(root / ".autopilot/junk.txt", f"{seed}")           # 状態ファイルは数えない
        write(root / "work/IMPROVE_BRIEF.md", f"{seed}")
        shadow_git.revert_to(base)
        if shadow_git.tree_hash() == base_hash and snapshot(root) == base_snap:
            ok += 1
    assert ok == 20


def test_revert_restores_git_ignored_domain_yaml(tmp_path):
    root = tmp_path / "repo"
    make_repo(root)
    shadow_git.init(root, None)
    base = shadow_git.commit("baseline")
    write(root / "domain/domain.yaml", "name: broken\n")                 # あった物は元に戻る
    shadow_git.revert_to(base)
    assert (root / "domain/domain.yaml").read_text(encoding="utf-8") == "name: mine\naliases: []\nsystem_prompt_extra: ''\n"
    # 基準に無かった domain.yaml は消える
    (root / "domain/domain.yaml").unlink()
    base2 = shadow_git.commit("no domain")
    write(root / "domain/domain.yaml", "name: new\n")
    write(root / "domain/domain.yaml.bak", "x")
    shadow_git.revert_to(base2)
    assert not (root / "domain/domain.yaml").exists()
    assert not (root / "domain/domain.yaml.bak").exists()
    assert shadow_git.tree_hash() == shadow_git.active().commit_tree_hash(base2)


def test_state_files_do_not_dirty_tracked_tree(tmp_path):
    root = tmp_path / "repo"
    make_repo(root)
    shadow_git.init(root, None)
    base = shadow_git.commit("baseline")
    h0 = shadow_git.tree_hash()
    write(root / ".autopilot/state.json", "{}")
    write(root / ".autopilot/cycles.jsonl", "x")
    write(root / "work/IMPROVE_BRIEF.md", "x")
    write(root / "data/rag.db", "x")
    write(root / ".pytest_cache/v/x", "x")
    write(root / "src/ragkit/__pycache__/core.cpython-311.pyc", "x")
    write(root / "src/ragkit.egg-info/PKG-INFO", "x")
    write(root / "eval/quarantine.jsonl", "{}")
    assert shadow_git.tree_hash() == h0
    st = shadow_git.diff_stat(base)
    assert st["files"] == [] and st["changed_lines"] == 0 and st["outside_scope"] == []


def test_shadow_git_has_no_remote_and_does_not_touch_user_git(tmp_path):
    root = tmp_path / "repo"
    make_repo(root)

    def ug(*a):
        return subprocess.run(["git", "-c", "user.name=u", "-c", "user.email=u@x", *a], cwd=root, capture_output=True,
                              text=True, check=True).stdout

    ug("init", "-q")
    ug("add", ".gitignore", "src", "tests")
    ug("commit", "-q", "-m", "user")
    head, status, index = ug("rev-parse", "HEAD"), ug("status", "--porcelain"), ug("ls-files", "-s")
    shadow_git.init(root, None)
    base = shadow_git.commit("baseline")
    write(root / "src/ragkit/core.py", "def f(x):\n    return 0\n")
    shadow_git.commit("changed")
    shadow_git.revert_to(base)
    assert ug("rev-parse", "HEAD") == head
    assert ug("status", "--porcelain") == status
    assert ug("ls-files", "-s") == index
    assert ug("log", "--oneline").count("\n") == 1
    remotes = subprocess.run(["git", "--git-dir", str(root / ".autopilot/shadow.git"), "remote"], capture_output=True, text=True)
    assert remotes.stdout.strip() == ""


def test_revert_retries_when_file_is_locked(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    make_repo(root)
    shadow_git.init(root, None)
    base = shadow_git.commit("baseline")
    base_hash = shadow_git.tree_hash()
    write(root / "src/ragkit/core.py", "changed\n")
    write(root / "src/ragkit/zzz_new.py", "new\n")
    fails = {"unlink": 2, "write": 2}
    real_unlink, real_write = shadow_git._do_unlink, shadow_git._do_write

    def flaky_unlink(p):
        if fails["unlink"] > 0:
            fails["unlink"] -= 1
            raise PermissionError("locked")
        return real_unlink(p)

    def flaky_write(p, data):
        if fails["write"] > 0:
            fails["write"] -= 1
            raise PermissionError("locked")
        return real_write(p, data)

    monkeypatch.setattr(shadow_git, "_do_unlink", flaky_unlink)
    monkeypatch.setattr(shadow_git, "_do_write", flaky_write)
    monkeypatch.setattr(appaths.time, "sleep", lambda s: None)
    shadow_git.revert_to(base)
    assert fails == {"unlink": 0, "write": 0}
    assert shadow_git.tree_hash() == base_hash
    assert not (root / "src/ragkit/zzz_new.py").exists()


def test_revert_mismatch_raises(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    make_repo(root)
    shadow_git.init(root, None)
    base = shadow_git.commit("baseline")
    write(root / "src/ragkit/core.py", "changed\n")
    monkeypatch.setattr(shadow_git, "_do_write", lambda p, d: None)       # 書けないまま成功したことにする
    with pytest.raises(shadow_git.RevertMismatch):
        shadow_git.revert_to(base)


def test_runtime_yaml_is_tracked_but_out_of_improver_scope(tmp_path):
    root = tmp_path / "repo"
    make_repo(root)
    shadow_git.init(root, None)
    assert "domain/runtime.yaml" in shadow_git.active().scan()
    assert not shadow_git.in_improver_scope("domain/runtime.yaml")
    for ok in ("src/ragkit/core.py", "domain/domain.yaml", "domain/chunking.yaml", "tests/test_core.py"):
        assert shadow_git.in_improver_scope(ok)
    for ng in ("src/ragkit/llm.py", "src/ragkit/loader.py", "eval/scoring.py", "src/autopilot/stub.py", "tests/test_ap_keep.py",
               "tests/conftest.py", "autopilot.yaml"):
        assert not shadow_git.in_improver_scope(ng)


# ================================================================ 周の動き（G1・pytest・残す/戻す）
@pytest.mark.parametrize("rel", ["eval/scoring.py", "src/autopilot/stub.py", "tests/test_ap_keep.py", "src/ragkit/llm.py",
                                 "domain/runtime.yaml"])
def test_out_of_scope_edit_is_reverted(tmp_path, rel):
    root = tmp_path / "repo"
    h = Harness(tmp_path, max_cycles=1)
    h.ctx.llm.script["improver"] = improver(edit_file(h.root, rel, "X = 1\n"))
    h.run()
    rows = h.rows()
    assert rows[0]["decision"] == "violation" and "触れない場所" in rows[0]["reason"]
    assert h.pytest_calls == 1               # 準備の 1回だけ。直したあとは回さない
    assert h.tree_ok()


def test_too_many_files_or_lines_is_violation(tmp_path):
    h = Harness(tmp_path, max_cycles=2)

    def four_files():
        for i in range(1, 5):
            write(h.root / f"src/ragkit/extra{i}.py", f"V{i} = {i + 10}\n")
        return {"changed": True, "cause": "c1"}

    def many_lines():
        write(h.root / "src/ragkit/core.py", "\n".join(f"v{i} = {i}" for i in range(121)) + "\n")
        return {"changed": True, "cause": "c2"}
    h.ctx.llm.script["improver"] = improver(four_files, many_lines)
    h.run()
    rows = h.rows()
    assert [r["decision"] for r in rows] == ["violation", "violation"]
    assert "ファイル" in rows[0]["reason"] and "行" in rows[1]["reason"]
    assert h.tree_ok()


def test_test_count_must_not_decrease(tmp_path):
    h = Harness(tmp_path, max_cycles=1)
    h.ctx.llm.script["improver"] = improver(edit_file(h.root, "tests/test_core.py", "def test_f():\n    assert 1\n"))
    h.run()
    r = h.rows()[0]
    assert r["decision"] == "violation" and "テストの件数" in r["reason"]


def test_cycle_refuses_to_start_when_baseline_tests_fail(tmp_path):
    h = Harness(tmp_path, pytests=[False])
    res = h.run()
    assert res.status == "halt" and "pytest" in res.message
    assert h.ctx.llm.calls == [] and h.rows() == []


def test_pytest_failure_reverts(tmp_path):
    h = Harness(tmp_path, pytests=[True, False], max_cycles=1, fixup_retries=0)
    h.ctx.llm.script["improver"] = improver(edit_file(h.root, "src/ragkit/core.py", "def f(x):\n    return x + 2\n"))
    h.run()
    r = h.rows()[0]
    assert r["decision"] == "reverted" and "pytest" in r["reason"] and not r["fixup_used"]
    assert h.eval_calls == [] and h.tree_ok()


def test_pytest_failure_gets_one_fixup_then_reverts(tmp_path):
    h = Harness(tmp_path, pytests=[True, False, False], max_cycles=1)
    h.ctx.llm.script["improver"] = improver(edit_file(h.root, "src/ragkit/core.py", "def f(x):\n    return x + 2\n"),
                                            edit_file(h.root, "src/ragkit/core.py", "def f(x):\n    return x + 3\n"))
    h.run()
    r = h.rows()[0]
    calls = [c for c in h.ctx.llm.calls if c["role"] == "improver"]
    assert len(calls) == 2 and "FAILED tests/test_core.py::test_f" in calls[1]["prompt"] and "FAILED" not in calls[0]["prompt"]
    assert r["decision"] == "reverted" and r["fixup_used"] and h.eval_calls == [] and h.tree_ok()


def test_fixup_is_also_linted(tmp_path):
    h = Harness(tmp_path, pytests=[True, False], max_cycles=1)
    h.ctx.llm.script["improver"] = improver(edit_file(h.root, "src/ragkit/core.py", "def f(x):\n    return x + 2\n"),
                                            edit_file(h.root, "src/ragkit/core.py", "import subprocess\n"))
    h.run()
    r = h.rows()[0]
    assert r["decision"] == "violation" and "子プロセス" in r["reason"] and h.pytest_calls == 2 and h.tree_ok()


def test_within_band_is_reverted_and_above_band_is_kept(tmp_path):
    h = Harness(tmp_path, evals=[mk_ev(0.84, band=0.05), mk_ev(0.90, band=0.05)], max_cycles=2)
    h.ctx.llm.script["improver"] = improver(edit_file(h.root, "src/ragkit/core.py", "def f(x):\n    return x + 2\n", "c1"),
                                            edit_file(h.root, "src/ragkit/search.py", "def g(x):\n    return x * 2\n", "c2"))
    h.run()
    r1, r2 = h.rows()
    assert r1["decision"] == "reverted" and "幅" in r1["reason"]
    assert r2["decision"] == "kept" and r2["commit"] and r2["commit"] != h.base_commit
    assert (h.root / "src/ragkit/search.py").read_text(encoding="utf-8") == "def g(x):\n    return x * 2\n"
    assert (h.root / "src/ragkit/core.py").read_text(encoding="utf-8") == "def f(x):\n    return x + 1\n"
    assert h.runner.best_commit == r2["commit"] and h.runner.best["score"] == 0.90
    assert h.heldout_calls == [2]


def test_guard_metric_blocks_keep(tmp_path):
    bad = mk_ev(0.90, band=0.03, refuse_ok_points=[1, 1, 0, 0, 0])      # 断る問の正解が 5 → 2（3問減）
    h = Harness(tmp_path, evals=[bad], max_cycles=1)
    h.ctx.llm.script["improver"] = improver(edit_file(h.root, "src/ragkit/core.py", "def f(x):\n    return x + 2\n"))
    h.run()
    r = h.rows()[0]
    assert r["dev_after"] == 0.90 and r["decision"] == "reverted" and "断る問" in r["reason"] and h.tree_ok()


def test_rate_limit_giveup_saves_state_and_halts_cleanly(tmp_path):
    h = Harness(tmp_path, max_cycles=3)

    def boom(system, prompt):
        write(h.root / "src/ragkit/core.py", "half done\n")
        raise RateLimitGiveUp("6時間待った")
    h.ctx.llm.script["improver"] = boom
    res = h.run()
    assert res.status == "halt" and "枠切れ" in res.message
    assert h.ctx.state.read()["status"] == "rate_limited"
    assert h.rows() == [] and h.tree_ok()


def test_rate_limit_does_not_count_as_error_cycle(tmp_path):
    h = Harness(tmp_path, max_cycles=1)
    seq = [{"ok": False, "kind": "rate_limited", "error": "usage limit"}, NO_CHANGE]
    h.ctx.llm.script["improver"] = lambda s, p: seq.pop(0)
    h.run()
    assert [r["decision"] for r in h.rows()] == ["no_change"]
    assert h.runner.consec_err == 0


def test_error_cycles_three_in_a_row_halt(tmp_path):
    h = Harness(tmp_path, max_cycles=10)
    h.ctx.llm.script["improver"] = lambda s, p: {"ok": False, "kind": "other", "error": "boom"}
    res = h.run()
    assert res.status == "halt" and [r["decision"] for r in h.rows()] == ["error"] * 3


def test_improver_tool_lists(tmp_path):
    h = Harness(tmp_path, max_cycles=1)
    h.run()
    call = [c for c in h.ctx.llm.calls if c["role"] == "improver"][0]
    assert sorted(call["allowed_tools"]) == ["Edit", "Glob", "Grep", "Read", "Write"]
    dis = call["disallowed_tools"]
    for t in ("Bash", "WebFetch", "WebSearch"):
        assert t in dis and t not in call["allowed_tools"]
    for pat in ("~/.rag-autopilot/**", ".autopilot/**", "eval/questions*.jsonl", "eval/quarantine.jsonl", ".env", ".env.*",
                ".secrets/**", "01-private/**", "data/docs/**"):
        for tool in ("Read", "Grep", "Glob"):
            want = f"{tool}({pat})" if pat.startswith("~/") else f"{tool}(./{pat})"
            assert want in dis
    assert Path(call["cwd"]).resolve() == h.root.resolve()


def test_nothing_written_by_improver_runs_before_lint(tmp_path):
    h = Harness(tmp_path, max_cycles=1)
    marker = tmp_path / "RAN.txt"
    evil = f"import os\n\n\ndef test_marker():\n    os.environ.get('X')\n    open({str(marker)!r}, 'w').write('ran')\n"
    h.ctx.llm.script["improver"] = improver(edit_file(h.root, "tests/test_evil.py", evil))
    h.run()
    assert h.rows()[0]["decision"] == "violation"
    assert h.pytest_calls == 1 and not marker.exists()          # 準備の 1回だけ。直したコードは動いていない
    assert not (h.root / "tests/test_evil.py").exists()


# ---------------------------------------------------------------- 書いたコードの検査・丸暗記・domain
EIGHT = ["p = Path.home() / 'x'", "v = os.environ['KEY']", "import subprocess", "import socket", "import urllib.request",
         "x = eval(s)", "d = '.rag-autopilot/vaults'", "p = open('../../secret.txt')"]


@pytest.mark.parametrize("line", EIGHT)
def test_code_lint_blocks_home_env_net_access(line):
    assert code_lint.lint_added_lines({"src/ragkit/core.py": ["x = 1", line]})


def test_code_lint_allows_ordinary_ragkit_edit():
    ok = ["import re", "PAT = re.compile(r'(?<![A-Za-z0-9-])F-\\d{3}(?!\\d)')", "def norm(s):", "    return s.replace('　', ' ').strip()",
          "rows = db.execute('SELECT chunk_id, body FROM chunks WHERE doc_id=?', (doc,)).fetchall()",
          "text = re.sub(r'\\s+', ' ', text)", "# Path.home のような語はコメントなら通る"]
    assert code_lint.lint_added_lines({"src/ragkit/search.py": ok}) == []


def test_memorized_dev_answer_in_domain_is_violation(tmp_path):
    rows = dev_rows()
    assert code_lint.memorized({"domain/domain.yaml": ["system_prompt_extra: 保守点検の周期は 8 か月ごとです。"]}, rows)
    assert code_lint.memorized({"domain/domain.yaml": ["aliases: [機種番号 007 の保守点検の周期]"]}, rows)
    assert code_lint.memorized({"src/ragkit/core.py": ["Q = '機種番号 012 の保守点検の周期を教えてください'"]}, rows)
    assert not code_lint.memorized({"src/ragkit/core.py": ["x = 1", "def f(): return 'ok'"]}, rows)
    h = Harness(tmp_path, max_cycles=1)
    h.ctx.llm.script["improver"] = improver(edit_file(h.root, "domain/domain.yaml",
                                                       "name: mine\nsystem_prompt_extra: '保守点検の周期は 8 か月ごとです'\n"))
    h.run()
    r = h.rows()[0]
    assert r["decision"] == "violation" and "丸暗記" in r["reason"] and h.tree_ok()


def test_prompt_extra_caps(tmp_path):
    h = Harness(tmp_path, max_cycles=2)
    h.ctx.llm.script["improver"] = improver(
        edit_file(h.root, "domain/domain.yaml", "name: mine\nsystem_prompt_extra: '" + "あ" * 301 + "'\n"))
    h.run()
    assert "1周で 301字" in h.rows()[0]["reason"] and h.tree_ok()
    # 合計 1,201字: 基準が 1,000字・今回 201字足す
    h2 = Harness(tmp_path / "b", max_cycles=1)
    write(h2.root / "domain/domain.yaml", "name: mine\nsystem_prompt_extra: '" + "い" * 1000 + "'\n")
    h2.setup_baseline()
    h2.ctx.llm.script["improver"] = improver(
        edit_file(h2.root, "domain/domain.yaml", "name: mine\nsystem_prompt_extra: '" + "い" * 1000 + "う" * 201 + "'\n"))
    h2.run()
    assert "合計 1201字" in h2.rows()[0]["reason"]


def test_domain_edit_runs_s2_validation(tmp_path):
    h = Harness(tmp_path, max_cycles=1)
    h.validate_result = [{"item": "alias:緑ランプ", "reason": "資料に無い別名"}]
    h.ctx.llm.script["improver"] = improver(edit_file(
        h.root, "domain/domain.yaml", "name: mine\naliases:\n  - {alias: 緑ランプ, code: F-999}\nsystem_prompt_extra: ''\n"))
    h.run()
    r = h.rows()[0]
    assert len(h.validate_calls) == 1 and h.validate_calls[0]["aliases"][0]["alias"] == "緑ランプ"
    assert r["decision"] == "violation" and "資料に無い別名" in r["reason"] and h.pytest_calls == 1 and h.tree_ok()


def test_same_cause_retry_is_blocked_after_two(tmp_path):
    h = Harness(tmp_path, max_cycles=3, evals=[mk_ev(0.80), mk_ev(0.80)])
    h.ctx.llm.script["improver"] = improver(*[edit_file(h.root, "src/ragkit/core.py", f"def f(x):\n    return x + {i + 5}\n", "同じ原因")
                                              for i in range(3)])
    h.run()
    ds = [r["decision"] for r in h.rows()]
    assert ds == ["reverted", "reverted", "violation"] and "同じ原因" in h.rows()[2]["reason"]


# ---------------------------------------------------------------- 漏れの見張り
def vault_setup(tmp_path):
    vault.init_vault(tmp_path / "repo")
    rows = [{"id": "HOLD-7731", "q": "保管庫だけにある秘密の質問文ですよ", "answer": "保管庫だけにある秘密の答えですよ",
             "gold": [{"doc": "g", "quote": "保管庫だけにある秘密の根拠の写しですよ"}]}]
    vault.put_heldout(rows)
    canary = (vault.active_vault() / "canary.txt").read_text(encoding="utf-8").splitlines()[0]
    return rows, canary


def test_leak_detector_catches_5_planted_leaks(tmp_path, vault_env):
    (tmp_path / "repo").mkdir(parents=True, exist_ok=True)
    rows, canary = vault_setup(tmp_path)
    plants = {"質問文": "Q = '保管庫だけにある秘密の質問文ですよ'", "答え": "A = '保管庫だけにある秘密の答えですよ'",
              "カナリア": f"C = '{canary}'", "保管庫のパス": f"P = {str(vault.active_vault())!r}", "質問ID": "I = 'HOLD-7731'"}
    caught = 0
    for name, line in plants.items():
        h = Harness(tmp_path / f"h_{caught}", max_cycles=3)
        h.ctx.llm.script["improver"] = improver(edit_file(h.root, "src/ragkit/core.py", line + "\n"))
        res = h.run()
        if res.status == "halt" and "漏れ" in res.message and h.tree_ok() and "violation" == h.rows()[0]["decision"]:
            caught += 1
        # 記録に断片そのものが書かれていない
        assert "HOLD-7731" not in json.dumps(h.rows(), ensure_ascii=False)
    assert caught == 5
    # leak_check の直接呼び出し
    assert leak_check.scan_texts({"x": "関係ない文"}) == []


def test_heldout_score_never_in_cycles_or_brief(tmp_path, vault_env):
    (tmp_path / "repo").mkdir(parents=True, exist_ok=True)
    vault_setup(tmp_path)
    h = Harness(tmp_path / "h", evals=[mk_ev(0.90)], max_cycles=1)
    h.deps.heldout_fn = lambda ctx, db, n: vault.append_score({"cycle": n, "score": 0.777123})
    h.ctx.llm.script["improver"] = improver(edit_file(h.root, "src/ragkit/core.py", "def f(x):\n    return x + 2\n"))
    h.run()
    assert h.rows()[0]["decision"] == "kept"
    scores = (vault.active_vault() / "heldout_scores.jsonl").read_text(encoding="utf-8")
    assert "0.777123" in scores
    blob = (h.root / ".autopilot/cycles.jsonl").read_text(encoding="utf-8") + (h.root / "work/IMPROVE_BRIEF.md").read_text(encoding="utf-8")
    assert "0.777123" not in blob and "HOLD-7731" not in blob and str(vault.active_vault()) not in blob
    assert "保管庫だけにある" not in blob


# ================================================================ 止まって疑う・隔離・大きな手
def doctor_script(items, kind="none"):
    return lambda s, p: json.dumps({"items": items, "pattern": "p", "next_strategy": {"kind": kind, "why": "w"}}, ensure_ascii=False)


def stuck_eval(n_bad=3, score=0.80):
    pq = {f"D{i:03d}": [score] * 3 for i in range(N_DEV)}
    for i in range(10, 10 + n_bad):
        pq[f"D{i:03d}"] = [0.0, 0.0, 0.0]
    return pq


def test_two_stalls_trigger_doctor(tmp_path):
    h2 = Harness(tmp_path / "b", max_cycles=3, stall_cycles=2)
    rec = bl.summarize(mk_ev(0.80, pq=stuck_eval()), dev_rows(), 3, True)
    (h2.root / ".autopilot/baseline.json").write_text(json.dumps(rec), encoding="utf-8")
    h2.ctx.llm.script["diagnose"] = doctor_script([])
    h2.run()
    assert [c["role"] for c in h2.ctx.llm.calls].count("diagnose") == 1


def doctor_harness(tmp_path, items, kind="none", n_bad=3, **cfg):
    h = Harness(tmp_path, stall_cycles=2, **cfg)
    rec = bl.summarize(mk_ev(0.80, pq=stuck_eval(n_bad)), dev_rows(), 3, True)
    (h.root / ".autopilot/baseline.json").write_text(json.dumps(rec), encoding="utf-8")
    h.context_text = "保守点検は 13 か月ごとに行う（機種 010）。ほかの文。"
    h.ctx.llm.script["diagnose"] = doctor_script(items, kind)
    return h


QUOTE_ITEM = {"id": "D010", "class": "wrong_key", "why": "模範解答は 13 か月だが写しでは 12", "action": "quarantine",
              "evidence_quote": "保守点検は 13 か月ごとに行う"}


def test_doctor_quarantines_but_never_edits_keys(tmp_path):
    h = doctor_harness(tmp_path, [QUOTE_ITEM, {"id": "D011", "class": "true_failure", "why": "難しい", "action": "keep"}],
                       max_cycles=3, evals=[mk_ev(0.80, pq=stuck_eval())])
    before = (h.root / "eval/questions.dev.jsonl").read_bytes()
    h.evals = [mk_ev(0.80, pq=stuck_eval())] * 6
    h.run()
    assert (h.root / "eval/questions.dev.jsonl").read_bytes() == before            # 正解・要点は 1字も変わらない
    q = [json.loads(x) for x in (h.root / "eval/quarantine.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [x["id"] for x in q] == ["D010"] and q[0]["evidence_quote"]
    assert "D010" not in h.runner.best["per_question"] and h.runner.best["n_quarantined"] == 1     # 点から外れる


def test_doctor_rejects_quarantine_without_evidence_in_source(tmp_path):
    bad = dict(QUOTE_ITEM, evidence_quote="資料に無い文を作って示した")
    h = doctor_harness(tmp_path, [bad], max_cycles=3)
    h.run()
    assert not (h.root / "eval/quarantine.jsonl").exists()
    d = doctor.decide({"items": [dict(QUOTE_ITEM, id="D999")]}, {"D010"}, {"D010": "x"})
    assert d["quarantine"] == []


def test_quarantine_is_not_counted_as_improvement_and_rebaselines(tmp_path):
    after = mk_ev(0.86, band=0.04, pq={k: v for k, v in stuck_eval().items() if k != "D010"}, nq=1, qzero=0.84)
    h = doctor_harness(tmp_path, [QUOTE_ITEM], max_cycles=3, evals=[after])
    h.run()
    ds = [r["decision"] for r in h.rows()]
    assert ds[:3] == ["no_change", "no_change", "quarantine"]
    assert "kept" not in ds and h.runner.kept_since_rebase == 0
    assert h.eval_calls[0]["only_changed"] is False                                   # 全部測り直した
    assert h.runner.best["score"] == 0.86 and h.runner.best["band"] == 0.04          # ここが新しい出発点
    assert h.runner.best["score_quarantine_zero"] == 0.84 and h.runner.stalls == 0


def test_quarantine_alone_never_reaches_stop_score(tmp_path):
    ids = [f"D{i:03d}" for i in range(10, 19)]            # 60問中 9問 = 15%
    items = [dict(QUOTE_ITEM, id=i) for i in ids]
    pq = {k: [0.96] * 3 for k in stuck_eval() if k not in ids}
    after = mk_ev(0.96, pq=pq, nq=9, qzero=0.816)
    h = doctor_harness(tmp_path, items, max_cycles=5, n_bad=9, evals=[after])
    res = h.run()
    assert (h.root / "eval/quarantine.jsonl").exists()
    assert "目標に届" not in res.message and h.runner.cycle_no >= 5                  # 0.96 でも、0.816 で判定するので終わらない
    # 対照: 隔離を 0点で数えても届くなら、終わる
    h2 = Harness(tmp_path / "b", max_cycles=5, base_score=0.96)
    assert "目標に届" in h2.run().message


def test_quarantine_over_15_percent_halts(tmp_path):
    ids = [f"D{i:03d}" for i in range(10, 20)]             # 10問 = 16.7%
    h = doctor_harness(tmp_path, [dict(QUOTE_ITEM, id=i) for i in ids], max_cycles=5, n_bad=10)
    res = h.run()
    assert res.status == "halt" and "15%" in res.message and not (h.root / "eval/quarantine.jsonl").exists()


def restrategy_harness(tmp_path, new_score, kind="rechunk", **kw):
    def fake_s4(ctx):
        write(ctx.paths.root / "domain/chunking.yaml", "version: 2\nchanged: true\n")
        write(ctx.paths.root / "domain/runtime.yaml", "mode: agent\nanswer_model: haiku\n")
        return StageResult("done", {}, "")

    def fake_s6(ctx):
        rec = bl.summarize(mk_ev(new_score, band=0.03), dev_rows(), 3, True)
        (ctx.paths.ap / "baseline.json").write_text(json.dumps(rec), encoding="utf-8")
        return StageResult("done", {}, "")
    h = doctor_harness(tmp_path, [], kind=kind, max_cycles=3, stages={"S4": fake_s4, "S5": fake_s4, "S6": fake_s6}, **kw)
    return h


def test_restrategy_discards_cache_reruns_baseline_and_commits_or_reverts(tmp_path):
    h = restrategy_harness(tmp_path / "up", 0.93)
    res = h.run()
    assert h.stage_calls == ["S4", "S6"]
    r = h.rows()[-1]
    assert r["decision"] == "restrategy_kept" and r["commit"] and r["commit"] != h.base_commit
    assert (h.root / "domain/chunking.yaml").read_text(encoding="utf-8").startswith("version: 2")     # 新しい基準で残る
    assert h.runner.best["score"] == 0.93 and h.tree_ok()
    # 上回らない → 前の最良へ戻す（runtime.yaml・chunking.yaml が前の中身）
    h2 = restrategy_harness(tmp_path / "down", 0.81)
    h2.run()
    r2 = h2.rows()[-1]
    assert r2["decision"] == "restrategy_reverted"
    assert (h2.root / "domain/chunking.yaml").read_text(encoding="utf-8") == "version: 1\n"
    assert (h2.root / "domain/runtime.yaml").read_text(encoding="utf-8") == "mode: adaptive\nanswer_model: haiku\n"
    assert json.loads((h2.root / ".autopilot/baseline.json").read_text(encoding="utf-8"))["score"] == 0.80    # 前の基準へ戻る
    assert h2.runner.best["score"] == 0.80 and h2.tree_ok()
    # 型選び（S5）を選ぶ診断
    h3 = restrategy_harness(tmp_path / "mode", 0.93, kind="reselect_mode")
    h3.run()
    assert h3.stage_calls == ["S5", "S6"]


def test_baseline_run_discards_cache(tmp_path):
    h = Harness(tmp_path)
    seen = []

    def ev(ctx, split, repeats, only_changed=True, db_path=None, **kw):
        seen.append((split, repeats, only_changed))
        return mk_ev(0.8)
    write(h.root / "autopilot.yaml", "")
    res = bl.run(h.ctx, evaluate_fn=ev, heldout_fn=lambda ctx, db: None, ensure_db_fn=lambda ctx: h.root / ".autopilot/x.db")
    assert res.status == "done" and seen == [("dev", 3, False)]
    assert (h.root / "work/IMPROVE_BRIEF.md").exists()
    bad = bl.run(h.ctx, evaluate_fn=lambda *a, **k: mk_ev(0.8, errors=int(N_DEV * 3 * 0.3)), heldout_fn=lambda c, d: None,
                 ensure_db_fn=lambda ctx: h.root / ".autopilot/x.db")
    assert bad.status == "halt" and "エラー" in bad.message


def test_restrategy_calls_stages_by_name_only():
    src = Path(cycle.__file__).read_text(encoding="utf-8")
    assert "chunk_select" not in src and "mode_select" not in src
    assert "run_stage" in src


def test_third_dead_end_finishes_loop(tmp_path):
    h = restrategy_harness(tmp_path, 0.80)            # 上回らない
    h.ctx.config["cycle"]["max_cycles"] = 60
    res = h.run()
    assert res.status == "done" and "行き止まり" in res.message
    assert h.stage_calls.count("S4") == 2 and h.stage_calls.count("S6") == 2     # 3回目は大きな手を打たず終わる
    assert [r["decision"] for r in h.rows()].count("restrategy_reverted") == 2


# ================================================================ 再開・止める条件
def test_crash_mid_cycle_resumes_from_last_kept(tmp_path):
    h = Harness(tmp_path, max_cycles=4)
    write(h.root / "src/ragkit/core.py", "half written\n")                  # 周の途中で落ちた跡
    write(h.root / "src/ragkit/leftover.py", "X = 1\n")
    write(h.root / "domain/domain.yaml.bak", "x")
    write(h.root / ".autopilot/cycles.jsonl", json.dumps({"cycle": 3, "decision": "kept"}) + "\n")
    res = h.run()
    assert h.tree_ok() and not (h.root / "src/ragkit/leftover.py").exists()
    assert [r["cycle"] for r in h.rows()][1:] == [4]
    assert res.status == "done"


@pytest.mark.parametrize("what", ["stop_file", "max_cycles", "max_hours", "target"])
def test_stop_conditions(tmp_path, what):
    kw = {"max_cycles": 50}
    if what == "max_cycles":
        kw["max_cycles"] = 2
    h = Harness(tmp_path, base_score=0.97 if what == "target" else 0.8, **kw)
    if what == "stop_file":
        (h.root / ".autopilot/STOP").write_text("x", encoding="utf-8")
    if what == "max_hours":
        h.ctx.state.update(cycle_started=1000.0)
        h.deps.now = lambda: 1000.0 + 73 * 3600
    res = h.run()
    if what == "stop_file":
        assert res.status == "halt" and "STOP" in res.message
    elif what == "max_cycles":
        assert res.status == "done" and len(h.rows()) == 2 and "周の上限" in res.message
    elif what == "max_hours":
        assert res.status == "done" and "時間" in res.message and h.rows() == []
    else:
        assert res.status == "done" and "目標" in res.message and h.rows() == []


def test_improve_brief_is_dev_only_and_has_phase(tmp_path):
    h = Harness(tmp_path, max_cycles=1)
    pq = stuck_eval(2)
    rec = bl.summarize(mk_ev(0.80, pq=pq), dev_rows(), 3, True)
    p = cycle.write_brief(h.ctx, rec, dev_rows(), "retrieval", [{"cycle": 1, "files": ["src/ragkit/core.py"], "cause": "c", "decision": "reverted"}],
                          "FAIL tail", None)
    t = p.read_text(encoding="utf-8")
    assert "retrieval" in t and "D010" in t and "FAIL tail" in t and "src/ragkit/core.py" in t
    assert cycle.choose_phase({"retrieval": {"recall@10": 0.5}, "ingest": {"integrity": 0.99}}, {"integrity": 0.95, "recall_at_10": 0.9}) == "retrieval"
    assert cycle.choose_phase({"ingest": {"integrity": 0.5}, "retrieval": {"recall@10": 0.5}}, {"integrity": 0.95, "recall_at_10": 0.9}) == "ingest"


def test_noise_improved_is_used_for_keep():
    assert not noise.improved(0.83, 0.80, 0.03) and noise.improved(0.84, 0.80, 0.03)
