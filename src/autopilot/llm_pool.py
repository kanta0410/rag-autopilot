"""LLM の層。`claude -p` を起こす場所はここだけ（pytest などの子も run_tree を通す）。

- 役 → モデル / 同時 concurrency 本 / JSON の取り出し / 失敗の種類 / 枠切れの待ち / 1時間の上限 / calls.jsonl（中身は書かない）
- 子では名前が _API_KEY で終わる環境変数（と drop_env_names）を外す。外したあとに残っていたら起こさず例外。
- 時間切れは孫まで木ごと止める（Windows: taskkill /F /T /PID・POSIX: プロセスの組ごと killpg）。
"""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ragkit.llm import claude_exe, classify_failure, clean_env
from ragkit.safe_text import safe_argv0, safe_model, safe_tool_names

DEFAULT_LLM_CFG = {
    "concurrency": 3,
    "timeout_sec": 240,
    "max_calls_per_hour": 1200,
    "rate_limit_patterns": ["usage limit", "rate limit", "limit reached"],
    "rate_limit_waits_min": [5, 15, 30, 60],
    "rate_limit_max_wait_hours": 6,
    "drop_env_suffixes": ["_API_KEY"],
    "drop_env_names": ["ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX"],
}

# 役 → モデル（docs/AGENTS_PLAN.md の 2章・autopilot.example.yaml の models と同じ名前）
DEFAULT_ROLE_MODELS = {
    "profiler": "sonnet", "relation": "sonnet", "synthesizer": "opus", "domain_critic": "sonnet",
    "chunk_planner": "opus", "question_writer": "sonnet", "question_solver": "haiku", "answerer": "haiku",
    "judge": "sonnet", "improver": "sonnet", "doctor": "opus", "auditor": "opus",
    # PC の KB(docs/PC_KB_DESIGN.md)
    "pc_card": "sonnet", "pc_core": "sonnet", "pc_voice": "sonnet", "pc_index": "sonnet",
    "pc_questions": "sonnet", "pc_eval": "haiku",
}

# 古い名前 → 今の名前（別名として受ける）
ROLE_ALIASES = {
    "synth": "synthesizer", "chunk_policy": "chunk_planner", "qgen": "question_writer",
    "qverify": "question_solver", "answer": "answerer", "diagnose": "doctor", "audit": "auditor",
}


class UnknownRole(ValueError):
    """知らない役の名前。弱いモデルが黙って使われないよう、必ず例外にする。"""


def canonical_role(role: str) -> str:
    return ROLE_ALIASES.get(role, role)


class RateLimitGiveUp(RuntimeError):
    """枠切れの待ちが rate_limit_max_wait_hours を超えた。上の層が状態を保存して止まる（落とさない）。"""


class ApiKeyLeak(RuntimeError):
    """子の環境に外すべき変数が残っている。起こさない。"""


# ---------------------------------------------------------------- 木ごと止める
def kill_tree_command(pid: int, platform: str | None = None) -> list[str] | None:
    """Windows は taskkill のコマンド、POSIX は None（killpg を使う）。"""
    if (platform or os.name) == "nt":
        return ["taskkill", "/F", "/T", "/PID", str(pid)]
    return None


def kill_tree(proc: subprocess.Popen, platform: str | None = None, runner=subprocess.run) -> None:
    cmd = kill_tree_command(proc.pid, platform)
    if cmd is not None:
        try:
            runner(cmd, capture_output=True, timeout=30)
        except Exception:  # noqa: BLE001
            pass
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def run_tree(cmd, timeout, env=None, cwd=None, input_text: str | None = None) -> dict:
    """子を起こす。時間切れなら孫まで止める。返す: {returncode, stdout, stderr, timed_out}。"""
    kw: dict = {}
    if os.name != "nt":
        kw["start_new_session"] = True
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace", env=env, cwd=cwd, **kw)
    timed_out = False
    try:
        out, err = proc.communicate(input=input_text, timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=15)
        except Exception:  # noqa: BLE001
            out, err = "", ""
    return {"returncode": proc.returncode, "stdout": out or "", "stderr": err or "", "timed_out": timed_out}


# ---------------------------------------------------------------- JSON の取り出し
def extract_json(text: str):
    """返答から JSON を取り出す（コードフェンス・前後の文を許す）。無ければ None。"""
    if not text:
        return None
    t = text.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    cands = [m.group(1).strip()] if m else []
    cands.append(t)
    dec = json.JSONDecoder()
    for c in cands:
        for i, ch in enumerate(c):
            if ch in "{[":
                try:
                    obj, _ = dec.raw_decode(c[i:])
                    return obj
                except ValueError:
                    continue
    return None


def _json_ok(obj, required) -> bool:
    return isinstance(obj, dict) and all(k in obj for k in (required or []))


# ---------------------------------------------------------------- 本体
class LLMPool:
    def __init__(self, cfg: dict | None = None, ledger_path=None, exe=None, sleep=time.sleep, clock=time.time,
                 tmp_dir=None):
        self.tmp_dir = str(tmp_dir) if tmp_dir else None   # 指示書の一時ファイルの置き場(pc は作業フォルダの中)
        cfg = cfg or {}
        c = dict(DEFAULT_LLM_CFG)
        c.update(cfg["llm"] if isinstance(cfg.get("llm"), dict) else cfg)
        self.cfg = c
        # 優先: 上位の models（設定全体）> llm の中の models > 既定。古い名前は今の名前に直して入れる
        merged = dict(DEFAULT_ROLE_MODELS)
        for src in (c.get("models"), cfg.get("models") if isinstance(cfg.get("llm"), dict) else None):
            for k, v in (src or {}).items():
                merged[canonical_role(k)] = v
        self.models = merged
        self.ledger_path = Path(ledger_path) if ledger_path else None
        self._exe = exe
        self._sleep, self._clock = sleep, clock
        self._lock = threading.Lock()
        self._stamps: list[float] = []
        self.cwd = tempfile.gettempdir()   # 親に CLAUDE.md が無い場所

    # --- 部品
    def model_for(self, role: str) -> str:
        r = canonical_role(role)
        if r not in self.models:
            raise UnknownRole(f"知らない役: {role!r}（使える役: {', '.join(sorted(self.models))}）")
        return self.models[r]

    def _exe_cmd(self) -> list[str]:
        e = self._exe if self._exe is not None else claude_exe()
        cmd = list(e) if isinstance(e, (list, tuple)) else [e]
        if not cmd:
            raise ValueError("実行ファイルの指定が不正です")
        cmd[0] = safe_argv0(str(cmd[0]))
        return cmd

    def _child_env(self) -> dict:
        env = clean_env(self.cfg["drop_env_suffixes"], self.cfg["drop_env_names"])
        env["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] = "1"
        return env

    def _checked_env(self) -> dict:
        env = self._child_env()
        sfx = tuple(s.upper() for s in self.cfg["drop_env_suffixes"])
        names = {n.upper() for n in self.cfg["drop_env_names"]}
        bad = [k for k in env if k.upper().endswith(sfx) or k.upper() in names]
        if bad:
            raise ApiKeyLeak(f"子の環境に外すべき変数が残っている（{len(bad)}個）。起こさない")
        return env

    def _base_cmd(self, model: str, sysfile: str, tools_args: list[str]) -> list[str]:
        model = safe_model(model)
        return [*self._exe_cmd(), "-p", "--model", model, *tools_args, "--no-session-persistence",
                "--disable-slash-commands", "--strict-mcp-config", "--setting-sources", "project",
                "--system-prompt-file", sysfile, "--output-format", "json"]

    def _throttle(self) -> None:
        cap = int(self.cfg["max_calls_per_hour"])
        while True:
            with self._lock:
                now = self._clock()
                self._stamps = [t for t in self._stamps if now - t < 3600]
                if len(self._stamps) < cap:
                    self._stamps.append(now)
                    return
                wait = 3600 - (now - self._stamps[0]) + 1
            self._sleep(max(wait, 1))

    def _ledger(self, role, model, sec, ok, kind) -> None:
        if not self.ledger_path:
            return
        row = {"time": round(self._clock(), 1), "role": role, "model": model, "sec": sec, "ok": ok, "kind": kind}
        with self._lock:
            self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.ledger_path, "a", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def _once(self, model, system, prompt, tools_args, cwd, timeout) -> dict:
        env = self._checked_env()
        self._throttle()
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8", newline="\n",
                                         dir=self.tmp_dir) as f:
            f.write(system)
            sysfile = f.name
        t0 = time.time()
        try:
            r = run_tree(self._base_cmd(model, sysfile, tools_args), timeout, env, cwd, prompt)
        finally:
            try:
                os.unlink(sysfile)
            except OSError:
                pass
        sec = round(time.time() - t0, 2)
        if r["timed_out"]:
            return {"ok": False, "text": "", "error": f"timeout {timeout}s", "kind": "timeout", "sec": sec}
        raw = r["stdout"]
        d = None
        try:
            d = json.loads(raw)
        except ValueError:
            pass
        result = (d.get("result") if isinstance(d, dict) else None) or ""
        is_err = bool(d.get("is_error")) if isinstance(d, dict) else False
        if r["returncode"] == 0 and d is not None and not is_err and result.strip():
            return {"ok": True, "text": result, "error": None, "kind": "ok", "sec": sec}
        blob = " ".join([result, r["stderr"], raw if d is None else ""])
        kind = classify_failure(blob, self.cfg["rate_limit_patterns"])
        if kind == "other" and r["returncode"] == 0 and d is None:
            kind = "bad_output"
        return {"ok": False, "text": "", "error": f"exit {r['returncode']}: {blob.strip()[:300]}",
                "kind": kind, "sec": sec}

    def _invoke(self, role, system, prompt, tools_args, cwd, timeout) -> dict:
        model = self.model_for(role)
        waited_min, i = 0.0, 0
        waits = list(self.cfg["rate_limit_waits_min"]) or [60]
        limit_min = float(self.cfg["rate_limit_max_wait_hours"]) * 60
        while True:
            r = self._once(model, system, prompt, tools_args, cwd, timeout)
            self._ledger(role, model, r["sec"], r["ok"], r["kind"])
            if r["kind"] != "rate_limited":
                return r
            w = waits[i] if i < len(waits) else waits[-1]
            i += 1
            if waited_min + w > limit_min:
                raise RateLimitGiveUp(f"枠切れの待ちが {self.cfg['rate_limit_max_wait_hours']} 時間を超えた")
            waited_min += w
            self._sleep(w * 60)

    # --- 契約
    def call(self, role: str, system: str, prompt: str) -> dict:
        return self._invoke(role, system, prompt, ["--tools", ""], self.cwd, self.cfg["timeout_sec"])

    def call_json(self, role: str, system: str, prompt: str, required: list[str]):
        for _ in range(2):
            r = self.call(role, system, prompt)
            if not r["ok"]:
                continue
            obj = extract_json(r["text"])
            if _json_ok(obj, required):
                return obj
        return None

    def map(self, role: str, jobs: list[tuple[str, str]]) -> list[dict]:
        n = max(1, int(self.cfg["concurrency"]))
        with ThreadPoolExecutor(max_workers=n) as ex:
            return list(ex.map(lambda j: self.call(role, j[0], j[1]), jobs))

    def as_llm(self, role: str):
        return lambda system, prompt: self.call(role, system, prompt)

    def spawn_agent(self, role, prompt, system, allowed_tools, disallowed_tools, cwd, timeout_min) -> dict:
        allowed = safe_tool_names(allowed_tools)
        disallowed = safe_tool_names(disallowed_tools)
        args = ["--tools", ",".join(allowed), "--allowedTools", ",".join(allowed)]
        if disallowed:
            args += ["--disallowedTools", ",".join(disallowed)]
        return self._invoke(role, system, prompt, args, str(cwd), int(timeout_min * 60))


# ---------------------------------------------------------------- 偽物
class FakeLLMPool:
    """テスト用。script: {役: callable(system, prompt) -> str | dict}。claude は起こさない。"""

    def __init__(self, script: dict | None = None):
        self.script = dict(script or {})
        self.calls: list[dict] = []

    def _run(self, role, system, prompt) -> dict:
        self.calls.append({"role": role, "system": system, "prompt": prompt})
        fn = self.script.get(role)
        if fn is None:
            return {"ok": False, "text": "", "error": f"no script for {role}", "kind": "other", "sec": 0.0}
        out = fn(system, prompt)
        if isinstance(out, dict) and "ok" in out:
            out.setdefault("kind", "ok" if out["ok"] else "other")
            out.setdefault("sec", 0.0)
            out.setdefault("error", None)
            return out
        text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
        return {"ok": True, "text": text, "error": None, "kind": "ok", "sec": 0.0}

    def call(self, role, system, prompt):
        return self._run(role, system, prompt)

    def call_json(self, role, system, prompt, required):
        for _ in range(2):
            r = self._run(role, system, prompt)
            if r["ok"]:
                obj = extract_json(r["text"])
                if _json_ok(obj, required):
                    return obj
        return None

    def map(self, role, jobs):
        return [self._run(role, s, p) for s, p in jobs]

    def as_llm(self, role):
        return lambda system, prompt: self._run(role, system, prompt)

    def spawn_agent(self, role, prompt, system, allowed_tools, disallowed_tools, cwd, timeout_min):
        r = self._run(role, system, prompt)
        self.calls[-1].update(allowed_tools=allowed_tools, disallowed_tools=disallowed_tools, cwd=str(cwd))
        return r
