"""LLM 呼び出し。LLM は `llm(system, prompt) -> {"ok", "text", ...}` という関数として渡す。

- claude-cli: Claude Code のサブスクで、1回ごとにまっさらな `claude -p` を起こす（ステートレス・API 課金なし）。
  名前が _API_KEY で終わる環境変数は子プロセスに渡さない（渡すと API キーの方が使われ、課金される）。
  ツールを使わせず（--tools ""）、本人の CLAUDE.md・設定・フックを読ませない。
- extractive: LLM を呼ばない。先頭の資料の先頭の文をそのまま答えにする（配線と評価の動作確認用。品質の評価には使わない）。
- 失敗（終了コード≠0・時間切れ・空の返答）は同じ呼び出しを1回だけ再試行し、だめなら ok=False で返す。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time

from .safe_text import safe_argv0, safe_model

CLAUDE = shutil.which("claude") or "claude"
_CWD = tempfile.gettempdir()   # 親フォルダに CLAUDE.md が無い場所で起こす


def claude_exe() -> str:
    """claude の実行ファイル。RAGKIT_CLAUDE_EXE があればそれ（試験用の偽物への差し替え口）。"""
    return os.environ.get("RAGKIT_CLAUDE_EXE") or CLAUDE


def clean_env(suffixes=("_API_KEY",), names=()) -> dict:
    """子に渡す環境。名前が suffixes で終わるもの・names に一致するものを外す（設定から受ける）。"""
    sfx = tuple(s.upper() for s in suffixes)
    nm = {n.upper() for n in names}
    return {k: v for k, v in os.environ.items() if not k.upper().endswith(sfx) and k.upper() not in nm}


def classify_failure(text: str, patterns=("usage limit", "rate limit", "limit reached"), timed_out: bool = False) -> str:
    """失敗の種類: rate_limited | timeout | other。"""
    if timed_out:
        return "timeout"
    low = (text or "").lower()
    if any(p.lower() in low for p in patterns):
        return "rate_limited"
    return "other"


def call_claude(system: str, prompt: str, model: str = "haiku", timeout: int = 240,
                drop_suffixes=("_API_KEY",), drop_names=()) -> dict:
    model = safe_model(model)
    env = clean_env(drop_suffixes, drop_names)
    env["CLAUDE_CODE_DISABLE_CLAUDE_MDS"] = "1"
    assert not any(k.upper().endswith("_API_KEY") for k in env)
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        f.write(system)
        sysfile = f.name
    cmd = [safe_argv0(claude_exe()), "-p", "--model", model, "--tools", "", "--no-session-persistence", "--disable-slash-commands",
           "--strict-mcp-config", "--setting-sources", "project", "--system-prompt-file", sysfile,
           "--output-format", "json"]
    last = ""
    timed_out = False
    try:
        for attempt in (1, 2):
            t = time.time()
            timed_out = False
            try:
                p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", env=env,
                                   cwd=_CWD, timeout=timeout)
                if p.returncode == 0:
                    d = json.loads(p.stdout)
                    if not d.get("is_error") and (d.get("result") or "").strip():
                        return {"ok": True, "text": d["result"], "sec": round(time.time() - t, 2),
                                "attempts": attempt, "error": None}
                    last = f"is_error/空の返答: {str(d.get('result'))[:200]}"
                else:
                    last = f"exit {p.returncode}: {(p.stderr or p.stdout)[:300]}"
            except Exception as e:  # noqa: BLE001
                last = f"{type(e).__name__}: {str(e)[:300]}"
                timed_out = isinstance(e, subprocess.TimeoutExpired)
        return {"ok": False, "text": "", "sec": None, "attempts": 2, "error": last,
                "kind": classify_failure(last, timed_out=timed_out)}
    finally:
        try:
            os.unlink(sysfile)
        except OSError:
            pass


_RES = re.compile(r"【資料1】chunk_id: (\S+) ／ 文書: (.+?)(?: ／ 文書番号:[^／]*)? ／ p\.(\d+)(?:-\d+)? ／[^\n]*\n(.*?)(?=\n【資料2】|\n【適用判定】|\n【質問】)", re.S)


def extractive_llm(system: str, prompt: str) -> dict:
    if "調査エージェント" in system:
        return {"ok": True, "text": '{"done": true}', "error": None}
    if "証拠チェッカー" in system:
        return {"ok": True, "text": '{"sufficient": true, "missing": ""}', "error": None}
    m = _RES.search(prompt)
    if not m:
        out = {"answer": "", "citations": [], "refused": True}
    else:
        cid, doc, page, body = m.group(1), m.group(2), int(m.group(3)), m.group(4).strip()
        first = re.split(r"(?<=。)\s*|(?<=\.)\s+", re.sub(r"\s+", " ", body))[0][:200]
        out = {"answer": f"{first}【{doc} p.{page}】", "citations": [{"doc": doc, "page": page, "chunk_id": cid}], "refused": False}
    return {"ok": True, "text": json.dumps(out, ensure_ascii=False), "error": None}


def get_llm(provider: str = "claude-cli", model: str = "haiku"):
    if provider == "claude-cli":
        return lambda system, prompt: call_claude(system, prompt, model)
    if provider == "extractive":
        return extractive_llm
    raise ValueError(f"provider は claude-cli / extractive のどちらか: {provider}")
