"""T02: 設定・状態・段の表・保管庫の合格のテスト。claude も API も呼ばない。"""
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

from autopilot import cli, paths as paths_mod, preflight, stages, state as st, vault  # noqa: E402
from autopilot.config import ConfigError, build_config, load_config, load_runtime, save_runtime  # noqa: E402
from autopilot.paths import Paths, retry_io  # noqa: E402


class CountingLLM:
    """偽の LLM プール。呼ばれた回数を数える。"""

    def __init__(self):
        self.calls = []

    def call(self, role, system, prompt):
        self.calls.append(role)
        return {"ok": True, "text": "OK", "error": None, "kind": "ok", "sec": 0.0}


def make_repo(tmp_path, consent=True, **extra):
    root = tmp_path / "repo"
    (root / "data" / "docs").mkdir(parents=True)
    (root / "data" / "docs" / "a.md").write_text("# 見出し\n本文です。\n", encoding="utf-8")
    cfg = {"consent": {"send_to_claude": consent}, "profile": "smoke"}
    cfg.update(extra)
    (root / "autopilot.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    return root


@pytest.fixture()
def fake_claude(monkeypatch):
    monkeypatch.setenv("RAGKIT_CLAUDE_EXE", sys.executable)


@pytest.fixture()
def fake_stages(monkeypatch):
    """S0〜S2 の偽の段。どの段が動いたかを log に残す。"""
    log = []
    table = []
    for name in ("S0", "S1", "S2"):
        mod = types.ModuleType(f"fake_ap_{name}")

        def run(ctx, _n=name):
            log.append(_n)
            return stages.StageResult("done", {"n": _n}, "")
        mod.run = run
        monkeypatch.setitem(sys.modules, mod.__name__, mod)
        table.append((name, mod.__name__))
    monkeypatch.setattr(stages, "STAGES", table)
    return log


def make_ctx(root, config=None, llm=None):
    p = Paths(root)
    p.ensure()
    cfg = config or load_config(p.config_file)
    return stages.Ctx(config=cfg, paths=p, state=st.State(p.state_file), llm=llm, log=lambda m: None)


# ---- 設定 ----
def test_example_config_loads_and_unknown_key_rejected():
    cfg = load_config(ROOT / "autopilot.example.yaml")
    assert cfg["consent"]["send_to_claude"] is False
    assert cfg["questions"]["dev"] == 60 and cfg["models"]["synthesizer"] == "opus"
    with pytest.raises(ConfigError):
        build_config({"nonsense_key": 1})
    with pytest.raises(ConfigError):
        build_config({"cycle": {"max_cycles": 3, "bogus": 1}})
    with pytest.raises(ConfigError):
        build_config({"profile": "huge"})
    q = build_config({"profile": "quick"})
    assert (q["questions"]["dev"], q["questions"]["heldout"], q["eval"]["repeats"], q["cycle"]["max_cycles"]) == (30, 15, 1, 5)
    d = build_config({"profile": "deep"})
    assert (d["questions"]["dev"], d["cycle"]["max_cycles"], d["cycle"]["max_hours"]) == (100, 150, 72)
    assert build_config({"profile": "quick", "questions": {"dev": 45}})["questions"]["dev"] == 45   # 利用者の値が勝つ


def test_run_refuses_without_consent(tmp_path, capsys):
    root = make_repo(tmp_path, consent=False)
    made = []

    def factory(config, paths):
        made.append(1)
        return CountingLLM()

    rc = cli.main(["--root", str(root), "run", "--yes"], llm_factory=factory)
    assert rc == 2
    assert made == []                       # LLM プールすら作らない = 呼び出し 0回
    assert "同意" in capsys.readouterr().err


# ---- 状態 ----
def test_state_write_is_atomic(tmp_path, monkeypatch):
    p = Paths(tmp_path)
    s = st.State(p.state_file)
    s.update(stage="S1", status="running")
    before = p.state_file.read_text(encoding="utf-8")

    def boom(*a, **k):
        raise RuntimeError("途中で切れた")
    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(RuntimeError):
        s.update(stage="S2")
    monkeypatch.undo()
    assert p.state_file.read_text(encoding="utf-8") == before
    assert s.read()["stage"] == "S1"
    assert not list(p.ap.glob("*.tmp"))     # 一時ファイルを残さない
    with pytest.raises(TypeError):          # 文字にできない値でも、前のファイルは壊れない
        s.update(stage="S2", band=object())
    assert s.read()["stage"] == "S1"


def test_done_marker_invalidated_when_input_hash_changes(tmp_path):
    root = make_repo(tmp_path)
    p = Paths(root)
    p.ensure()
    cfg = load_config(p.config_file)
    h = st.stage_hashes(p, cfg)
    for name in st.STAGE_NAMES:
        st.mark_done(p, name, h[name])
    assert st.first_pending(p, h) is None
    # 資料を変える → S1 から後ろがやり直し（S0 は残る）
    (root / "data" / "docs" / "a.md").write_text("# 見出し\n本文を変えた。\n", encoding="utf-8")
    h2 = st.stage_hashes(p, cfg)
    assert st.first_pending(p, h2) == "S1"
    assert st.is_done(p, "S0", h2["S0"]) and not any(st.is_done(p, s, h2[s]) for s in st.STAGE_NAMES[1:])
    # 設定を変える（質問の数）→ S3 から後ろ
    (root / "data" / "docs" / "a.md").write_text("# 見出し\n本文です。\n", encoding="utf-8")
    cfg3 = build_config({"profile": "smoke", "consent": {"send_to_claude": True}, "questions": {"dev": 7}})
    h3 = st.stage_hashes(p, cfg3)
    assert st.first_pending(p, h3) == "S3"
    # 秘密らしい名前のファイルを足しても、ハッシュは変わらない（開かない・数えない）
    (root / "data" / "docs" / ".env").write_text("X=1", encoding="utf-8")
    assert st.stage_hashes(p, cfg) == h


def test_resume_starts_at_first_stage_without_done(tmp_path, fake_stages):
    root = make_repo(tmp_path)
    ctx = make_ctx(root)
    h = {n: f"h{n}" for n, _ in stages.STAGES}
    st.mark_done(ctx.paths, "S0", h["S0"])
    st.mark_done(ctx.paths, "S1", h["S1"])
    start = st.first_pending(ctx.paths, h, order=[n for n, _ in stages.STAGES])
    assert start == "S2"
    res = stages.run_pipeline(ctx, h, start=start)
    assert res["status"] == "done" and fake_stages == ["S2"]       # S0・S1 は飛ばす
    assert st.first_pending(ctx.paths, h, order=["S0", "S1", "S2"]) is None


# ---- 鍵 ----
def test_lock_blocks_second_run_while_first_process_alive(tmp_path):
    lock_path = tmp_path / "lock"
    code = (
        "import sys\n"
        "from autopilot.state import ProcessLock\n"
        f"l = ProcessLock({str(lock_path)!r})\n"
        "assert l.acquire()\n"
        "print('locked', flush=True)\n"
        "sys.stdin.readline()\n"
    )
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    child = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, text=True)
    try:
        assert child.stdout.readline().strip() == "locked"
        mine = st.ProcessLock(lock_path)
        assert mine.acquire() is False                 # 別のプロセスが握っている間は始めない
    finally:
        child.stdin.close()
        child.wait(timeout=20)
    mine = st.ProcessLock(lock_path)
    assert mine.acquire() is True                      # 終われば OS が外す
    mine.release()


def test_lock_file_left_by_dead_process_does_not_block(tmp_path):
    lock_path = tmp_path / "lock"
    lock_path.write_text("", encoding="utf-8")
    (tmp_path / "lock.pid").write_text("999999", encoding="utf-8")      # 死んだプロセスの古い PID
    lock = st.ProcessLock(lock_path)
    assert lock.acquire() is True
    assert lock.holder_pid() == os.getpid()
    lock.release()
    (tmp_path / "lock.pid").write_text(str(os.getpid()), encoding="utf-8")  # 自分の PID が書いてあっても握っていなければ始められる
    again = st.ProcessLock(lock_path)
    assert again.acquire() is True
    again.release()


# ---- retry_io ----
def test_retry_io_retries_permission_error_then_succeeds(monkeypatch):
    waits = []
    monkeypatch.setattr(paths_mod.time, "sleep", lambda s: waits.append(s))
    n = {"c": 0}

    def flaky():
        n["c"] += 1
        if n["c"] < 3:
            raise PermissionError("掴まれている")
        return "ok"

    assert retry_io(flaky) == "ok"
    assert n["c"] == 3 and waits == [0.2, 0.4]


def test_retry_io_gives_up_after_5(monkeypatch):
    waits = []
    monkeypatch.setattr(paths_mod.time, "sleep", lambda s: waits.append(s))
    n = {"c": 0}

    def always():
        n["c"] += 1
        raise PermissionError("だめ")

    with pytest.raises(PermissionError):
        retry_io(always)
    assert n["c"] == 5 and waits == [0.2, 0.4, 0.8, 1.6]
    with pytest.raises(ValueError):                     # 別の例外はやり直さない
        retry_io(lambda: (_ for _ in ()).throw(ValueError("x")))


# ---- runtime ----
def test_load_runtime_defaults_and_roundtrip(tmp_path):
    p = Paths(tmp_path)
    assert load_runtime(p) == {"mode": "adaptive", "answer_model": "haiku"}
    save_runtime(p, {"mode": "normal", "answer_model": "sonnet", "unknown": 1})
    assert load_runtime(p) == {"mode": "normal", "answer_model": "sonnet"}
    assert "unknown" not in p.runtime_file.read_text(encoding="utf-8")
    p.runtime_file.write_text("mode: agent\nextra: 5\n", encoding="utf-8")
    assert load_runtime(p) == {"mode": "agent", "answer_model": "haiku"}   # 知らないキーは落とす
    with pytest.raises(ConfigError):
        save_runtime(p, {"mode": "weird"})


# ---- 段の表 ----
def test_run_stage_resolves_by_name_lazily(tmp_path, monkeypatch):
    # 1) import しただけでは、段のモジュールは何も読まれない
    code = ("import sys, autopilot.stages\n"
            "bad = [m for m in sys.modules if m.startswith('autopilot.') and m not in "
            "('autopilot.stages', 'autopilot.state', 'autopilot.paths')]\n"
            "print(','.join(bad))\n")
    out = subprocess.run([sys.executable, "-c", code], env={**os.environ, "PYTHONPATH": str(SRC)},
                         capture_output=True, text=True, timeout=60)
    assert out.stdout.strip() == "", out.stdout + out.stderr
    # 2) まだ無い段は「未実装」で止まる
    ctx = make_ctx(make_repo(tmp_path))
    monkeypatch.setattr(stages, "STAGES", [("S9", "autopilot_no_such_module_xyz")])
    r = stages.run_stage("S9", ctx)
    assert r.status == "halt" and "未実装" in r.message
    assert "autopilot_no_such_module_xyz" not in sys.modules
    # 3) 呼ぶときに名前で読んで run を呼ぶ
    mod = types.ModuleType("fake_ap_lazy")
    mod.run = lambda c: stages.StageResult("done", {"x": 1}, "ok")
    monkeypatch.setitem(sys.modules, "fake_ap_lazy", mod)
    monkeypatch.setattr(stages, "STAGES", [("S9", "fake_ap_lazy")])
    assert stages.run_stage("S9", ctx).outputs == {"x": 1}
    with pytest.raises(KeyError):
        stages.run_stage("S99", ctx)


def test_stop_flag_halts_after_current_step(tmp_path, monkeypatch):
    ctx = make_ctx(make_repo(tmp_path))
    seen = []
    table = []
    for name in ("S0", "S1", "S2"):
        mod = types.ModuleType(f"fake_stop_{name}")

        def run(c, _n=name):
            seen.append(_n)
            if _n == "S1":
                st.request_stop(c.paths)          # 2つ目の最中に ap stop
            return stages.StageResult("done")
        mod.run = run
        monkeypatch.setitem(sys.modules, mod.__name__, mod)
        table.append((name, mod.__name__))
    monkeypatch.setattr(stages, "STAGES", table)
    h = {n: f"h{n}" for n, _ in table}
    res = stages.run_pipeline(ctx, h)
    assert res["status"] == "stopped"
    assert seen == ["S0", "S1"]                                  # 今の 1手（S1）は最後まで走り、S2 は始めない
    assert st.is_done(ctx.paths, "S1", h["S1"]) and not st.is_done(ctx.paths, "S2", h["S2"])
    st.clear_stop(ctx.paths)
    assert not st.stop_requested(ctx.paths)


# ---- S0 準備 ----
def test_preflight_fails_when_free_disk_below_min(tmp_path, monkeypatch, fake_claude):
    root = make_repo(tmp_path)
    llm = CountingLLM()
    ctx = make_ctx(root, llm=llm)
    monkeypatch.setattr(preflight, "free_gb", lambda p: 1.0)
    res = preflight.run(ctx)
    assert res.status == "halt" and "ディスク" in res.message
    assert llm.calls == []                                       # 足りないものがあれば LLM は呼ばない
    monkeypatch.setattr(preflight, "free_gb", lambda p: 50.0)
    ok = preflight.run(ctx)
    assert ok.status == "done"
    assert llm.calls == ["answerer"]                             # つながるかの確認は 1回だけ
    assert (root / ".autopilot" / "plan.json").exists()
    problems, _ = preflight.check(build_config({"profile": "smoke"}), ctx.paths, llm=None)
    assert any("consent" in p for p in problems)                 # 同意なしは止まる


def test_preflight_lists_excluded_secret_like_files(tmp_path, monkeypatch, fake_claude):
    root = make_repo(tmp_path)
    docs = root / "data" / "docs"
    (docs / ".env").write_text("SECRET=1", encoding="utf-8")
    (docs / "id_rsa").write_text("KEY", encoding="utf-8")
    (docs / "server.pem").write_text("PEM", encoding="utf-8")
    (docs / ".secrets").mkdir()
    (docs / ".secrets" / "note.txt").write_text("x", encoding="utf-8")
    opened = []
    real_open = Path.open
    real_read = Path.read_bytes
    monkeypatch.setattr(Path, "open", lambda self, *a, **k: (opened.append(self.name), real_open(self, *a, **k))[1])
    monkeypatch.setattr(Path, "read_bytes", lambda self: (opened.append(self.name), real_read(self))[1])
    monkeypatch.setattr(preflight, "free_gb", lambda p: 50.0)
    ctx = make_ctx(root, llm=CountingLLM())
    res = preflight.run(ctx)
    assert res.status == "done"
    import json
    excluded = {e["path"] for e in json.loads((root / ".autopilot" / "excluded.json").read_text(encoding="utf-8"))}
    assert {".env", "id_rsa", "server.pem", ".secrets/note.txt"} <= excluded
    assert "a.md" not in excluded
    assert not {".env", "id_rsa", "server.pem", "note.txt"} & set(opened)   # 開いていない


# ---- 保管庫 ----
@pytest.fixture()
def vault_home(tmp_path, monkeypatch):
    base = tmp_path / "home" / ".rag-autopilot" / "vaults"
    monkeypatch.setattr(vault, "_VAULTS_ROOT", base)
    monkeypatch.setattr(vault, "_ACTIVE", None)
    return base


def test_vault_dir_name_is_random_and_not_in_child_env(tmp_path, vault_home):
    repo = tmp_path / "repo"
    repo.mkdir()
    a = vault.init_vault(repo)
    b = vault.init_vault(repo)
    assert a != b and len(a.name) == 32 and int(a.name, 16) >= 0
    # 子に渡す環境（鍵を外した親の環境）のどれにも、保管庫の名前も場所も入っていない
    child_env = preflight.strip_env(dict(os.environ), ["_API_KEY"], [])
    for v in child_env.values():
        assert a.name not in v and str(a) not in v and b.name not in v
    assert vault.find_vault(repo) in (a, b)             # 控えは保管庫の側にある（再開で探せる）


def test_vault_is_outside_repo_and_rejects_unknown_caller(tmp_path, vault_home):
    repo = tmp_path / "repo"
    repo.mkdir()
    d = vault.init_vault(repo)
    with pytest.raises(ValueError):
        d.resolve().relative_to(repo.resolve())          # リポジトリの下ではない
    vault.put_heldout([{"id": "H001", "q": "F-101 が出たら最初に何を確認する？", "answer": "吸込み側のバルブを確認する。"}])
    with pytest.raises(PermissionError):
        vault.load_heldout("improver")
    assert vault.load_heldout("evalrun")[0]["id"] == "H001"
    assert vault.load_heldout("final_report")
    vault.append_score({"run": 1, "score": 0.5})
    assert (d / "heldout_scores.jsonl").exists()
    # リポジトリの中に置こうとしたら拒否
    monkeypatch_root = repo / "inside"
    vault._VAULTS_ROOT = monkeypatch_root
    with pytest.raises(ValueError):
        vault.init_vault(repo)


def test_vault_leak_needles_include_canary_ids_and_paths(tmp_path, vault_home):
    repo = tmp_path / "repo"
    repo.mkdir()
    d = vault.init_vault(repo)
    q = "F-101 が出たら最初に何を確認する？"
    vault.put_heldout([{"id": "H007", "q": q, "answer": "吸込み側のバルブが開いているかを確認する。",
                        "gold": [{"file": "g.pdf", "page": 2, "quote": "F-101 が表示されたら、まず吸込み側のバルブが開いているか"}]}])
    needles = vault.leak_needles()
    canaries = (d / "canary.txt").read_text(encoding="utf-8").split()
    assert len(canaries) == 3 and all(c in needles for c in canaries)
    assert "H007" in needles and str(d) in needles and d.name in needles
    assert q in needles
    assert all(len(n) >= 12 or n == "H007" for n in needles)
    assert vault.find_leaks("吸込み側のバルブが開いているかを確認 とコメントに書いた")        # 12字以上の一致
    assert vault.find_leaks(f"# {canaries[0]}") == [canaries[0]]
    assert vault.find_leaks("天気の話だけ") == []


# ---- run --from ----
def _mark(root, upto, config=None):
    ctx = make_ctx(root)
    h = st.stage_hashes(ctx.paths, ctx.config)
    for n, _ in stages.STAGES:
        if n == upto:
            break
        st.mark_done(ctx.paths, n, h[n])
    return ctx


def test_run_from_blocks_when_earlier_stage_not_done(tmp_path, fake_stages, capsys):
    root = make_repo(tmp_path)
    _mark(root, "S1")           # S0 だけ done
    rc = cli.main(["--root", str(root), "run", "--from", "S2", "--yes"], llm_factory=lambda c, p: CountingLLM())
    assert rc == 2 and fake_stages == []
    assert "S1" in capsys.readouterr().err


def test_run_from_starts_at_given_stage(tmp_path, fake_stages):
    root = make_repo(tmp_path)
    _mark(root, "S2")           # S0・S1 が done
    rc = cli.main(["--root", str(root), "run", "--from", "S2"], llm_factory=lambda c, p: CountingLLM())
    assert rc == 0 and fake_stages == ["S2"]


def test_run_from_unknown_stage_is_usage_error(tmp_path, fake_stages, capsys):
    root = make_repo(tmp_path)
    assert cli.main(["--root", str(root), "run", "--from", "S99"], llm_factory=lambda c, p: CountingLLM()) == 1
    assert "S99" in capsys.readouterr().err
