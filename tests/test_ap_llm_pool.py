"""LLM の層（T03）。本物の claude は呼ばない。偽の claude（Python の小さなスクリプト）を差し込む。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from autopilot import llm_pool as LP
from autopilot.llm_pool import FakeLLMPool, LLMPool, RateLimitGiveUp, kill_tree, kill_tree_command, run_tree

FAKE = r'''
import json, os, sys
log = os.environ["FAKE_LOG"]
stdin = sys.stdin.read()
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "env_keys": sorted(os.environ), "stdin": stdin,
                        "md": os.environ.get("CLAUDE_CODE_DISABLE_CLAUDE_MDS")}) + "\n")
state = os.environ["FAKE_STATE"]
try:
    q = json.load(open(state, encoding="utf-8"))
except Exception:
    q = []
step = q.pop(0) if q else {"result": "OK"}
json.dump(q, open(state, "w", encoding="utf-8"))
if step.get("hang"):
    import time; time.sleep(60)
print(json.dumps({"result": step.get("result", ""), "is_error": step.get("is_error", False)}))
sys.exit(step.get("rc", 0))
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    script = tmp_path / "fake_claude.py"
    script.write_text(FAKE, encoding="utf-8")
    log, state = tmp_path / "log.jsonl", tmp_path / "state.json"
    monkeypatch.setenv("FAKE_LOG", str(log))
    monkeypatch.setenv("FAKE_STATE", str(state))
    for k in ("FOO_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(k, raising=False)

    class F:
        exe = [sys.executable, str(script)]

        def queue(self, steps):
            state.write_text(json.dumps(steps), encoding="utf-8")

        def runs(self):
            if not log.exists():
                return []
            return [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines() if x.strip()]

    return F()


def pool(fake, tmp_path, **cfg):
    sleeps = cfg.pop("sleeps", None)
    return LLMPool({"llm": cfg}, ledger_path=tmp_path / "calls.jsonl", exe=fake.exe,
                   sleep=(sleeps.append if sleeps is not None else (lambda s: None)))


def test_child_env_has_no_api_key(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FOO_API_KEY", "x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "x")
    p = pool(fake, tmp_path)
    assert p.call("answer", "sys", "hi")["ok"]
    keys = fake.runs()[0]["env_keys"]
    assert not [k for k in keys if k.upper().endswith("_API_KEY")]
    assert "ANTHROPIC_AUTH_TOKEN" not in keys
    # 残っていたら起こさずに例外
    monkeypatch.setattr(p, "_child_env", lambda: {**os.environ, "FOO_API_KEY": "x"})
    n = len(fake.runs())
    with pytest.raises(LP.ApiKeyLeak):
        p.call("answer", "sys", "hi")
    assert len(fake.runs()) == n


def test_child_flags(fake, tmp_path):
    p = pool(fake, tmp_path)
    p.call("answer", "sys", "hi")
    r = fake.runs()[0]
    a = r["argv"]
    assert "--no-session-persistence" in a
    assert a[a.index("--setting-sources") + 1] == "project"
    assert r["md"] == "1"
    assert a[a.index("--tools") + 1] == ""
    assert "hi" in r["stdin"]


def test_role_maps_to_model(fake, tmp_path):
    p = pool(fake, tmp_path, models={"answer": "haiku", "judge": "sonnet", "synth": "opus"})
    for role in ("answer", "judge", "synth"):
        p.call(role, "s", "q")
    models = [r["argv"][r["argv"].index("--model") + 1] for r in fake.runs()]
    assert models == ["haiku", "sonnet", "opus"]
    assert p.model_for("improver") == "sonnet"
    with pytest.raises(LP.UnknownRole):
        p.model_for("unknown_role")


def test_call_json_retries_once_then_returns_none(fake, tmp_path):
    p = pool(fake, tmp_path)
    fake.queue([{"result": "not json"}, {"result": 'ok ```json\n{"a": 1, "b": 2}\n```'}])
    assert p.call_json("qgen", "s", "q", ["a", "b"]) == {"a": 1, "b": 2}
    assert len(fake.runs()) == 2
    fake.queue([{"result": "x"}, {"result": '{"a": 1}'}])   # 必須キー b が無い
    assert p.call_json("qgen", "s", "q", ["a", "b"]) is None
    assert len(fake.runs()) == 4


def test_rate_limit_is_classified_and_waits_then_succeeds(fake, tmp_path):
    sleeps: list = []
    p = pool(fake, tmp_path, sleeps=sleeps)
    fake.queue([{"result": "Claude usage limit reached", "is_error": True, "rc": 1}, {"result": "done"}])
    r = p.call("answer", "s", "q")
    assert r["ok"] and r["text"] == "done"
    assert sleeps == [5 * 60]
    kinds = [json.loads(x)["kind"] for x in (tmp_path / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    assert kinds == ["rate_limited", "ok"]


def test_failure_kinds(fake, tmp_path):
    p = pool(fake, tmp_path)
    fake.queue([{"result": "boom", "is_error": True, "rc": 1}])
    assert p.call("answer", "s", "q")["kind"] == "other"
    p2 = pool(fake, tmp_path, timeout_sec=2)
    fake.queue([{"hang": True}])
    r = p2.call("answer", "s", "q")
    assert not r["ok"] and r["kind"] == "timeout"


def test_hourly_cap_blocks_and_resumes(fake, tmp_path):
    now = [1000.0]
    slept: list = []

    def sleep(s):
        slept.append(s)
        now[0] += s

    p = LLMPool({"llm": {"max_calls_per_hour": 2}}, exe=fake.exe, sleep=sleep, clock=lambda: now[0])
    for _ in range(3):
        assert p.call("answer", "s", "q")["ok"]
        now[0] += 10
    assert len(slept) == 1 and slept[0] > 3000      # 3回目は 1時間の窓が空くまで待った
    assert len(fake.runs()) == 3                    # 待ったあとで続きが走る


def test_map_runs_at_most_concurrency_at_once(tmp_path):
    p = LLMPool({"llm": {"concurrency": 3}})
    cur, peak, lock = [0], [0], threading.Lock()

    def fake_call(role, system, prompt):
        with lock:
            cur[0] += 1
            peak[0] = max(peak[0], cur[0])
        time.sleep(0.05)
        with lock:
            cur[0] -= 1
        return {"ok": True, "text": prompt, "error": None, "kind": "ok", "sec": 0.0}

    p.call = fake_call
    out = p.map("answer", [("s", str(i)) for i in range(12)])
    assert [o["text"] for o in out] == [str(i) for i in range(12)]   # 順序が保たれる
    assert 1 < peak[0] <= 3


def test_ledger_has_no_prompt_text(fake, tmp_path):
    p = pool(fake, tmp_path)
    p.call("answer", "システム文の秘密", "プロンプト本文ひまわりポンプ")
    text = (tmp_path / "calls.jsonl").read_text(encoding="utf-8")
    assert "ひまわり" not in text and "システム文" not in text
    row = json.loads(text.splitlines()[0])
    assert set(row) >= {"role", "model", "sec", "ok"}


def test_rate_limit_keeps_waiting_hourly_then_gives_up_cleanly_after_max_hours(fake, tmp_path):
    sleeps: list = []
    p = pool(fake, tmp_path, sleeps=sleeps)
    fake.queue([{"result": "rate limit", "is_error": True, "rc": 1}] * 12)
    with pytest.raises(RateLimitGiveUp):
        p.call("answer", "s", "q")
    mins = [s // 60 for s in sleeps]
    assert mins[:4] == [5, 15, 30, 60] and sum(mins[:4]) == 110
    assert all(m == 60 for m in mins[4:])        # そのあとは 60分おき
    assert 110 <= sum(mins) <= 360               # 110分では落ちず、6時間を超えない


def _alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True).stdout or b""
        return str(pid).encode() in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_timeout_kills_whole_process_tree(tmp_path):
    pidfile = tmp_path / "grandchild.pid"
    child = tmp_path / "child.py"
    child.write_text(
        "import subprocess, sys, time\n"
        f"g = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        f"open(r'{pidfile}', 'w').write(str(g.pid))\n"
        "time.sleep(120)\n", encoding="utf-8")
    t0 = time.time()
    r = run_tree([sys.executable, str(child)], timeout=3)
    assert r["timed_out"] and time.time() - t0 < 30
    gpid = int(pidfile.read_text())
    for _ in range(30):
        if not _alive(gpid):
            break
        time.sleep(0.2)
    assert not _alive(gpid)


def test_kill_tree_command_shapes():
    assert kill_tree_command(123, "nt") == ["taskkill", "/F", "/T", "/PID", "123"]
    assert kill_tree_command(123, "posix") is None
    calls = []

    class P:
        pid = 123

        def kill(self):
            pass

    kill_tree(P(), "nt", runner=lambda cmd, **k: calls.append(cmd))
    assert calls == [["taskkill", "/F", "/T", "/PID", "123"]]


def test_spawn_agent_passes_tool_lists_and_strips_keys(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FOO_API_KEY", "x")
    p = pool(fake, tmp_path)
    r = p.spawn_agent("improver", "直して", "sys", ["Read", "Edit"], ["Bash"], tmp_path, 1)
    assert r["ok"]
    run = fake.runs()[0]
    a = run["argv"]
    assert a[a.index("--allowedTools") + 1] == "Read,Edit"
    assert a[a.index("--disallowedTools") + 1] == "Bash"
    assert "Bash" not in a[a.index("--tools") + 1].split(",")
    assert not [k for k in run["env_keys"] if k.upper().endswith("_API_KEY")]


def test_fake_pool_follows_contract():
    f = FakeLLMPool({"answer": lambda s, p: '{"x": 1}', "judge": lambda s, p: {"ok": False, "error": "e"}})
    assert f.call_json("answer", "s", "p", ["x"]) == {"x": 1}
    assert f.as_llm("answer")("s", "p")["ok"]
    assert f.call("judge", "s", "p")["ok"] is False
    assert f.call("nope", "s", "p")["kind"] == "other"
    assert [r["ok"] for r in f.map("answer", [("s", "1"), ("s", "2")])] == [True, True]


def test_existing_ragkit_llm_contract_unchanged(monkeypatch):
    from ragkit import llm as L
    monkeypatch.setenv("FOO_API_KEY", "x")
    monkeypatch.setenv("KEEP_ME", "1")
    env = L.clean_env()
    assert "FOO_API_KEY" not in env and env["KEEP_ME"] == "1"
    assert "BAR" not in L.clean_env(("_API_KEY",), ("KEEP_ME",)) and "KEEP_ME" not in L.clean_env(names=("KEEP_ME",))
    fn = L.get_llm("extractive")
    assert fn("調査エージェント", "x")["ok"]
    with pytest.raises(ValueError):
        L.get_llm("nope")
    monkeypatch.setenv("RAGKIT_CLAUDE_EXE", "/fake/claude")
    assert L.claude_exe() == "/fake/claude"


# ---- 役の名前・models の置き場（統合の直し） ----
def test_default_roles_match_example_config():
    import yaml
    ex = yaml.safe_load((Path(__file__).resolve().parents[1] / "autopilot.example.yaml").read_text(encoding="utf-8"))
    assert set(LP.DEFAULT_ROLE_MODELS) == set(ex["models"])
    assert LP.DEFAULT_ROLE_MODELS == ex["models"]


def test_old_role_names_are_aliases_and_unknown_raises():
    p = LLMPool({})
    assert p.model_for("answer") == p.model_for("answerer") == "haiku"
    assert p.model_for("synth") == "opus" and p.model_for("diagnose") == "opus"
    assert p.model_for("question_solver") == "haiku"
    with pytest.raises(LP.UnknownRole):
        p.model_for("no_such_role")


def test_top_level_models_win_over_llm_models():
    p = LLMPool({"models": {"judge": "opus", "answer": "sonnet"}, "llm": {"models": {"judge": "haiku", "improver": "haiku"}}})
    assert p.model_for("judge") == "opus"        # 上位の models が優先
    assert p.model_for("answerer") == "sonnet"   # 古い名前のキーも直して読む
    assert p.model_for("improver") == "haiku"    # llm の中だけにあるものも生きる
    assert LLMPool({"models": {"judge": "opus"}}).model_for("judge") == "opus"   # llm が無くても読む
