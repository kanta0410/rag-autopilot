"""PowerShell スクリプトの構文と、決まり（_API_KEY を外す・push しない・秘密を読ませない）の確認。"""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = sorted((ROOT / "scripts").glob("*.ps1"))
SHELLS = [x for x in (shutil.which("pwsh"), shutil.which("powershell")) if x]


def test_expected_scripts_exist():
    names = {p.name for p in SCRIPTS}
    assert {"setup.ps1", "ingest.ps1", "ask.ps1", "eval.ps1", "improve_cycle.ps1"} <= names


@pytest.mark.skipif(not SHELLS, reason="PowerShell が無い")
@pytest.mark.parametrize("shell", SHELLS, ids=lambda p: Path(p).stem)
@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_powershell_syntax(script, shell):
    cmd = f"$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('{script}', [ref]$null, [ref]$e); if ($e) {{ $e | ForEach-Object {{ $_.Message }}; exit 1 }}"
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_improve_cycle_safety_rules():
    text = (ROOT / "scripts" / "improve_cycle.ps1").read_text(encoding="utf-8")
    common = (ROOT / "scripts" / "_common.ps1").read_text(encoding="utf-8")
    assert "_API_KEY" in common and "Remove(" in common          # 子プロセスから _API_KEY を外す
    assert "git push" not in text and "git push" not in common   # push はしない
    assert "reset --hard" in text and "git commit" in text      # 悪ければ戻す・良ければ残す
    assert "cycles.jsonl" in text
    for deny in ("eval/questions.jsonl", ".env", ".secrets", "01-private"):
        assert deny in text                                      # 質問ファイル（held-out）と秘密は読ませない


def test_scripts_have_bom_for_windows_powershell():
    for p in SCRIPTS:   # BOM が無いと Windows PowerShell 5.1 は日本語を ANSI として読み、文字列が壊れる
        assert p.read_bytes()[:3] == bytes([0xEF, 0xBB, 0xBF]), f"{p.name} に BOM が無い"


@pytest.mark.skipif(not SHELLS, reason="PowerShell が無い")
@pytest.mark.parametrize("shell", SHELLS, ids=lambda p: Path(p).stem)
def test_claude_arg_string_puts_prompt_first_and_quotes(shell):
    cmd = ('. "' + str(ROOT / "scripts" / "_common.ps1") + '"; '
           "Get-ClaudeArgString -Prompt 'hello world' -ClaudeArgs @('-p','--allowedTools','Read','say \"x\"')")
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    out = r.stdout.strip()
    assert out.startswith('-p "hello world" --allowedTools Read'), out   # プロンプトが可変長オプションより前
    assert out.endswith('"say \\"x\\""'), out                           # 引用符はバックスラッシュでエスケープ
