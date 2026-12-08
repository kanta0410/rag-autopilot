"""PowerShell スクリプトの構文と、決まり（_API_KEY を外す・push しない・秘密を読ませない）の確認。"""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = sorted((ROOT / "scripts").glob("*.ps1"))
SHELLS = [x for x in (shutil.which("pwsh"), shutil.which("powershell")) if x]


def test_expected_scripts_exist():
    names = {p.name for p in (ROOT / "scripts").iterdir() if p.is_file()}
    assert {"ap.ps1", "ap.sh", "setup.ps1", "setup.sh", "ingest.ps1", "ask.ps1", "eval.ps1", "improve_cycle.ps1"} <= names


@pytest.mark.skipif(not SHELLS, reason="PowerShell が無い")
@pytest.mark.parametrize("shell", SHELLS, ids=lambda p: Path(p).stem)
@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_powershell_syntax(script, shell):
    cmd = f"$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('{script}', [ref]$null, [ref]$e); if ($e) {{ $e | ForEach-Object {{ $_.Message }}; exit 1 }}"
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_improve_cycle_is_thin_entry_and_common_drops_api_key():
    text = (ROOT / "scripts" / "improve_cycle.ps1").read_text(encoding="utf-8")
    common = (ROOT / "scripts" / "_common.ps1").read_text(encoding="utf-8")
    assert "_API_KEY" in common and "Remove(" in common          # 子プロセスから _API_KEY を外す（既存の決まり）
    assert "'run'" in text and "'--from'" in text and "'S7'" in text   # 中身は autopilot の段（S7）
    assert "git " not in text                                    # 戻し・commit は autopilot 側（影の git）


def test_no_push_in_scripts():
    for p in (ROOT / "scripts").iterdir():
        if p.is_file():
            assert "git push" not in p.read_text(encoding="utf-8"), p.name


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


# ---- T12: macOS / Linux の入口（setup.sh・ap.sh）と Windows の ap.ps1 ----
SH_SCRIPTS = sorted((ROOT / "scripts").glob("*.sh"))
BASH = shutil.which("bash")


def test_sh_scripts_have_lf_and_shebang():
    for p in SH_SCRIPTS:
        raw = p.read_bytes()
        assert b"\r\n" not in raw, f"{p.name} に CRLF がある（LF にする）"
        text = raw.decode("utf-8")
        assert text.splitlines()[0] == "#!/usr/bin/env bash", p.name
        assert "set -euo pipefail" in text, p.name


def _fake_python3(dir_path: Path, version: str) -> None:
    f = dir_path / "python3"
    f.write_text("#!/bin/sh\necho " + version + "\n", encoding="utf-8", newline="\n")
    f.chmod(0o755)


@pytest.mark.skipif(not BASH or sys.platform == "win32", reason="bash（macOS/Linux）が無い。Windows の Git Bash は探し方が違う")
def test_setup_sh_dry_run_picks_python_311_plus_and_cpu_torch_on_linux():
    r = subprocess.run([BASH, str(ROOT / "scripts" / "setup.sh"), "--dry-run"], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
    m = re.search(r"選んだ Python: \S+ \((\d+)\.(\d+)\)", r.stdout)
    assert m and (int(m.group(1)), int(m.group(2))) >= (3, 11), r.stdout
    if sys.platform.startswith("linux"):
        assert "https://download.pytorch.org/whl/cpu" in r.stdout


@pytest.mark.skipif(not BASH, reason="bash が無い")
def test_setup_sh_rejects_old_python(tmp_path):
    fake = tmp_path / "bin"
    fake.mkdir()
    _fake_python3(fake, "3.9")
    env = {"PATH": f"{fake}{os.pathsep}/usr/bin{os.pathsep}/bin", "HOME": str(tmp_path)}
    r = subprocess.run([BASH, str(ROOT / "scripts" / "setup.sh"), "--dry-run"], capture_output=True, text=True,
                       env=env, cwd=ROOT)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "3.11" in r.stderr                                    # 入れ方を1行出して止まる


@pytest.mark.skipif(not BASH, reason="bash が無い")
def test_ap_wrappers_pass_args_through(tmp_path):
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "ap.sh").write_bytes((ROOT / "scripts" / "ap.sh").read_bytes())
    venv_bin = root / ".venv" / "bin"
    venv_bin.mkdir(parents=True)
    fake = venv_bin / "python"
    fake.write_text('#!/bin/sh\nprintf "%s\n" "$@"\n', encoding="utf-8", newline="\n")
    fake.chmod(0o755)
    question = "赤ランプ は？"
    r = subprocess.run([BASH, str(root / "scripts" / "ap.sh"), "ask", question, "--full"],
                       capture_output=True, text=True, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.stdout.splitlines() == ["-m", "autopilot", "ask", question, "--full"], r.stdout


@pytest.mark.skipif(not SHELLS or sys.platform != "win32", reason="Windows の PowerShell でだけ確かめる")
def test_ap_ps1_passes_args_through_to_autopilot():
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-File", str(ROOT / "scripts" / "ap.ps1"), "--help"],
                       capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "usage: ap" in r.stdout


def test_ap_wrapper_static_contract():
    ps = (ROOT / "scripts" / "ap.ps1").read_text(encoding="utf-8-sig")
    sh = (ROOT / "scripts" / "ap.sh").read_text(encoding="utf-8")
    assert "'-m' 'autopilot'" in ps and "@args" in ps           # .venv の python で autopilot を呼ぶだけ
    assert '-m autopilot "$@"' in sh


# ---- PC の KB: pc_setup.ps1 / pc.ps1 ----
def _run_ps(shell, *args):
    return subprocess.run([shell, "-NoProfile", "-NonInteractive", "-File", *map(str, args)],
                          capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT))


def test_pc_scripts_exist():
    names = {p.name for p in (ROOT / "scripts").iterdir() if p.is_file()}
    assert {"pc_setup.ps1", "pc.ps1"} <= names


@pytest.mark.skipif(not SHELLS, reason="PowerShell が無い")
@pytest.mark.parametrize("shell", SHELLS, ids=lambda p: Path(p).stem)
def test_pc_setup_dry_run_lists_stages(shell):
    r = _run_ps(shell, ROOT / "scripts" / "pc_setup.ps1", "-DryRun")
    assert r.returncode == 0, r.stdout + r.stderr
    for word in ("uv python install", "torch", "requirements", "できました"):
        assert word in r.stdout, r.stdout


@pytest.mark.skipif(not SHELLS, reason="PowerShell が無い")
@pytest.mark.parametrize("shell", SHELLS, ids=lambda p: Path(p).stem)
def test_pc_setup_without_uv_stops_with_setup_4(shell):
    r = _run_ps(shell, ROOT / "scripts" / "pc_setup.ps1", "-UvCommand", "no-such-uv-xyz")
    assert r.returncode != 0
    assert "uv が見つかりません" in r.stdout and "astral.sh/uv/install.ps1" in r.stdout, r.stdout + r.stderr


@pytest.mark.skipif(not SHELLS, reason="PowerShell が無い")
@pytest.mark.parametrize("shell", SHELLS, ids=lambda p: Path(p).stem)
def test_pc_start_dry_run_order_and_unknown_arg(shell):
    r = _run_ps(shell, ROOT / "scripts" / "pc.ps1", "-DryRun", "start")
    assert r.returncode == 0, r.stdout + r.stderr
    a, b, c = r.stdout.find("pc-scan"), r.stdout.find("pc-build --profile quick"), r.stdout.find("pc-ask")
    assert 0 <= a < b < c, r.stdout
    r = _run_ps(shell, ROOT / "scripts" / "pc.ps1", "-DryRun", "verify")
    assert r.returncode == 0 and "pc-verify" in r.stdout, r.stdout + r.stderr
    assert _run_ps(shell, ROOT / "scripts" / "pc.ps1", "nosuch").returncode == 1
    assert _run_ps(shell, ROOT / "scripts" / "pc.ps1").returncode == 1


@pytest.mark.parametrize("name", ["pc_setup.ps1", "pc.ps1"])
def test_pc_scripts_use_common_and_never_read_api_key(name):
    text = (ROOT / "scripts" / name).read_text(encoding="utf-8-sig")
    assert "ANTHROPIC_API_KEY" not in text
    assert '_common.ps1' in text and "_API_KEY" in text and "Remove-Item" in text
    assert "git push" not in text
