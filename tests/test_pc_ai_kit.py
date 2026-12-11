"""Auto PC Setup の道具一式(START.md・inspect・backup/restore・workspace・run・pack)。

決まり: 既定は何も変えない / 書くのは作業場の中だけ / 消さない / 秘密の値を書かない / PowerShell 5.1 でも動く。
PC の本物のユーザー環境変数は変えない(試験は -EnvScope Process と一時フォルダで回す)。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
S = ROOT / "scripts"
SHELLS = [x for x in (shutil.which("powershell"), shutil.which("pwsh")) if x]   # 5.1 を先に
WIN = sys.platform == "win32"
KIT_SCRIPTS = ["pc_ai_run.ps1", "pc_ai_inspect.ps1", "pc_ai_doctor.ps1", "pc_ai_backup.ps1",
               "pc_ai_restore.ps1", "pc_ai_workspace.ps1", "pc_ai_env.ps1", "pc_ai_pack.ps1"]
need_ps = pytest.mark.skipif(not (SHELLS and WIN), reason="Windows の PowerShell が無い")
SENTINEL = "sentinel-secret-value-9931"


def ps(shell, script, *args, env=None, stdin=None, cwd=None, timeout=300):
    r = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(S / script), *map(str, args)],
                       capture_output=True, env=env, input=stdin, cwd=cwd, timeout=timeout)
    out = r.stdout.decode("utf-8-sig", errors="replace")
    err = r.stderr.decode("utf-8", errors="replace")
    return r.returncode, out, err


def files_under(p: Path) -> set[str]:
    return {str(x.relative_to(p)) for x in p.rglob("*")} if p.exists() else set()


# ---- 静的な決まり ----
def test_kit_scripts_have_bom_and_crlf():
    for n in KIT_SCRIPTS:
        raw = (S / n).read_bytes()
        assert raw[:3] == b"\xef\xbb\xbf", n                      # 5.1 が日本語を壊さない
        assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b""), n


def test_read_only_inspect_has_no_changing_commands():
    text = (S / "pc_ai_inspect.ps1").read_text(encoding="utf-8-sig")
    for bad in ("Remove-Item", "Clear-", "Set-ItemProperty", "New-ItemProperty", "SetEnvironmentVariable", "Set-Content",
                "Stop-Process", "Copy-Item", "Move-Item", "winget", "Invoke-Expression", "GetEnvironmentVariable"):
        assert bad not in text, bad
    assert text.count("WriteAllText") == 1 and "if ($Out)" in text   # 書くのは -Out の1か所だけ


def test_no_script_deletes_outside_its_own_temp():
    for n in KIT_SCRIPTS:
        text = (S / n).read_text(encoding="utf-8-sig")
        hits = [ln for ln in text.splitlines() if re.search(r"\bRemove-Item\b|\brm\s|\bdel\s|Clear-RecycleBin", ln)
                and '"Env:' not in ln]                                  # この画面の中だけの _API_KEY を外す行は可
        if n == "pc_ai_pack.ps1":
            assert len(hits) == 1 and "ai-setup-kit-*" in hits[0], hits   # 自分が作った一時フォルダだけ
        else:
            assert not hits, (n, hits)
        assert "git push" not in text


def test_settings_template_denies_destructive_and_secret_reads():
    s = json.loads((ROOT / "templates" / "ai-setup" / "dot-claude" / "settings.json").read_text(encoding="utf-8"))
    p = s["permissions"]
    assert p["defaultMode"] == "default"
    assert p["disableBypassPermissionsMode"] == "disable"
    assert p["blockWritesOutsideWorkingDirectories"] is True
    deny = set(p["deny"])
    for rule in ("Read(./.env)", "Read(**/.env)", "Read(/_backup/**)", "Read(~/.ssh/**)", "Edit(/.claude/**)",
                 "Bash(rm *)", "PowerShell(Remove-Item *)", "PowerShell(Set-ItemProperty *)", "Bash(git clean *)",
                 "PowerShell(setx *)", "PowerShell(Clear-RecycleBin *)"):
        assert rule in deny, rule
    assert "allow" not in p                                            # 先回りの許可は置かない
    assert "Bash(git push *)" in p["ask"]
    for r in list(deny) + p["ask"]:
        assert re.fullmatch(r"[A-Za-z]+(\(.+\))?", r), r               # 形: Tool か Tool(中身)


def test_workspace_claude_md_says_stay_inside_and_never_delete():
    t = (ROOT / "templates" / "ai-setup" / "CLAUDE.md").read_text(encoding="utf-8")
    for w in ("フォルダの外は書かない", "消さない", "秘密を読まない", "PC の設定を変えない", "買わない"):
        assert w in t, w


def test_start_md_is_one_screen_numbered_and_usb_first():
    t = (ROOT / "START.md").read_text(encoding="utf-8")
    assert len(t.splitlines()) <= 60
    heads = re.findall(r"^\*\*(\d)\. ", t, flags=re.M)
    assert heads == ["1", "2", "3", "4", "5", "6"], heads
    order = [t.find(x) for x in ("Expand-Archive", "pc_ai_inspect.ps1", "pc_ai_run.ps1 -Apply", "claude --version", "cd C:\\work\\ai-setup\nclaude")]
    assert all(i >= 0 for i in order) and order == sorted(order), order
    assert "irm https://claude.ai/install.ps1 | iex" in t and "Unblock-File" in t and "pc_ai_restore.ps1" in t
    assert "ai-setup-kit.zip" in t and "使わない" in t                   # 私有の repo を客の PC で clone しない
    assert (ROOT / "README.md").read_text(encoding="utf-8").splitlines()[2].find("START.md") >= 0


def test_docs_state_checked_facts():
    inst = (ROOT / "docs" / "CLAUDE_CODE_INSTALL.md").read_text(encoding="utf-8")
    for w in ("code.claude.com/docs/en/setup", "ANTHROPIC_API_KEY", "サンドボックスは使えない", "claude doctor", "無料プランでは使えない"):
        assert w in inst, w
    chk = (ROOT / "docs" / "PC_CHECK.md").read_text(encoding="utf-8")
    assert "Home では使えない" in chk and "\\|" not in chk                # コピペで壊れる \| を置かない
    doc = (ROOT / "docs" / "AUTO_PC_SETUP.md").read_text(encoding="utf-8")
    assert "C:\\work\\ai-setup\\_backup" in doc and "WSL2 だけ" in doc


# ---- inspect ----
@need_ps
@pytest.mark.parametrize("shell", SHELLS, ids=lambda p: Path(p).stem)
def test_inspect_json_no_scan_writes_nothing_and_judges(shell, tmp_path):
    env = dict(os.environ, GEMINI_API_KEY=SENTINEL)
    code, out, err = ps(shell, "pc_ai_inspect.ps1", "-Json", "-NoScan", env=env, cwd=tmp_path)
    assert code == 0, out + err
    assert SENTINEL not in out and SENTINEL not in err
    d = json.loads(out)
    assert d["ram"]["total_gb"] > 0 and d["cpu"]["threads"] > 0 and d["disks"]
    ids = {p["id"] for p in d["pipelines"]}
    assert {"claude_code", "local_llm", "whisper", "wsl_docker", "windows_sandbox"} <= ids
    sb = next(p for p in d["pipelines"] if p["id"] == "windows_sandbox")
    if d["os"]["is_home"]:
        assert sb["level"] == "不可"                                   # Home では Windows Sandbox は使えない
    assert files_under(tmp_path) == set()


@need_ps
def test_inspect_human_output_and_out_file(tmp_path):
    out_file = tmp_path / "r.txt"
    code, out, err = ps(SHELLS[0], "pc_ai_inspect.ps1", "-NoScan", "-Out", out_file)
    assert code == 0, out + err
    for w in ("この PC", "組めるもの", "節約の候補", "起動時に動くもの", "何も変えていません"):
        assert w in out, w
    assert out_file.read_bytes()[:3] == b"\xef\xbb\xbf"
    assert files_under(tmp_path) == {"r.txt"}


# ---- backup / restore ----
@need_ps
@pytest.mark.parametrize("shell", SHELLS, ids=lambda p: Path(p).stem)
def test_backup_dry_run_writes_nothing(shell, tmp_path):
    code, out, _ = ps(shell, "pc_ai_backup.ps1", "-Root", tmp_path / "ws", "-EnvScope", "Process", "-HomeDir", tmp_path)
    assert code == 0 and "dry-run" in out
    assert not (tmp_path / "ws").exists()


@need_ps
@pytest.mark.parametrize("shell", SHELLS, ids=lambda p: Path(p).stem)
def test_backup_masks_secrets_copies_configs_and_restore_plans(shell, tmp_path):
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".gitconfig").write_text("[user]\n\tname = test\n", encoding="utf-8")
    (home / ".claude" / "settings.json").write_text('{"x": 1}', encoding="utf-8")
    (home / ".claude.json").write_text('{"a": 1}', encoding="utf-8")
    env = dict(os.environ, ZZ_PLAIN_VALUE="hello-plain", ZZ_FAKE_API_KEY=SENTINEL, ZZ_SOME_TOKEN=SENTINEL,
               ZZ_DB_PASS=SENTINEL, ZZ_DATABASE_URL=SENTINEL)
    code, out, err = ps(shell, "pc_ai_backup.ps1", "-Root", tmp_path / "ws", "-Apply", "-EnvScope", "Process", "-HomeDir", home, env=env)
    assert code == 0, out + err
    dirs = list((tmp_path / "ws" / "_backup").iterdir())
    assert len(dirs) == 1
    b = dirs[0]
    for f in ("env_user.json", "path_user.txt", "path_machine.txt", "installed_apps.tsv", "manifest.json", "RESTORE.md",
              "files/gitconfig.bak", "files/claude_settings.bak"):
        assert (b / f).exists(), f
    blob = "".join(p.read_text(encoding="utf-8-sig", errors="replace") for p in b.rglob("*") if p.is_file())
    assert SENTINEL not in blob and SENTINEL not in out             # 秘密の値は控えにも画面にも出ない
    vars_ = {v["name"]: v for v in json.loads((b / "env_user.json").read_text(encoding="utf-8-sig"))["vars"]}
    assert vars_["ZZ_PLAIN_VALUE"]["value"] == "hello-plain"
    assert vars_["ZZ_FAKE_API_KEY"]["secret"] is True and vars_["ZZ_FAKE_API_KEY"]["value"] is None
    assert files_under(home) == {".claude", ".claude\\settings.json", ".gitconfig", ".claude.json"}   # 元は触らない

    # 戻す計画(dry-run): 値が変わったものを出す・秘密は触らない・何も書かない
    (home / ".gitconfig").write_text("[user]\n\tname = changed\n", encoding="utf-8")
    (home / ".claude.json").write_text('{"a": 2}', encoding="utf-8")      # Claude が書き換えた想定
    env2 = dict(env, ZZ_PLAIN_VALUE="changed", ZZ_NEW_AFTER="x")
    before = files_under(b)
    code, out, err = ps(shell, "pc_ai_restore.ps1", "-From", b, "-EnvScope", "Process", env=env2)
    assert code == 0, out + err
    assert re.search(r"\[set\s*\] ZZ_PLAIN_VALUE", out) and re.search(r"\[added\s*\] ZZ_NEW_AFTER", out)
    assert re.search(r"\[keep\s*\] ZZ_FAKE_API_KEY", out) and "gitconfig" in out and "dry-run" in out
    assert files_under(b) == before
    assert "changed" in (home / ".gitconfig").read_text(encoding="utf-8")

    # -Apply: ファイルを戻し、戻す前の今を before_restore に残す
    code, out, err = ps(shell, "pc_ai_restore.ps1", "-From", b, "-EnvScope", "Process", "-Apply", env=env2)
    assert code == 0, out + err
    assert "name = test" in (home / ".gitconfig").read_text(encoding="utf-8")
    assert (home / ".claude.json").read_text(encoding="utf-8") == '{"a": 2}'   # 既定ではログインを巻き戻さない
    pre = [p for p in b.iterdir() if p.name.startswith("before_restore_")]
    assert len(pre) == 1 and "changed" in (pre[0] / "gitconfig.now").read_text(encoding="utf-8")
    assert SENTINEL not in "".join(p.read_text(encoding="utf-8-sig", errors="replace") for p in pre[0].rglob("*") if p.is_file())


@need_ps
def test_restore_refuses_missing_backup(tmp_path):
    code, out, _ = ps(SHELLS[0], "pc_ai_restore.ps1", "-From", tmp_path)
    assert code == 2 and "見つかりません" in out


# ---- workspace ----
@need_ps
@pytest.mark.parametrize("shell", SHELLS, ids=lambda p: Path(p).stem)
def test_workspace_dry_run_then_apply_never_overwrites(shell, tmp_path):
    root = tmp_path / "ai-setup"
    code, out, _ = ps(shell, "pc_ai_workspace.ps1", "-Root", root)
    assert code == 0 and "dry-run" in out and not root.exists()
    code, out, err = ps(shell, "pc_ai_workspace.ps1", "-Root", root, "-Apply")
    assert code == 0, out + err
    for f in ("CLAUDE.md", ".claude/settings.json", ".gitignore", ".ai-setup-root", "projects", "logs"):
        assert (root / f).exists(), f
    json.loads((root / ".claude" / "settings.json").read_text(encoding="utf-8"))
    (root / "CLAUDE.md").write_text("持ち主が直した", encoding="utf-8")
    code, out, _ = ps(shell, "pc_ai_workspace.ps1", "-Root", root, "-Apply")
    assert code == 0 and "既にある・触らない" in out
    assert (root / "CLAUDE.md").read_text(encoding="utf-8") == "持ち主が直した"
    assert files_under(tmp_path) == {"ai-setup"} | {"ai-setup\\" + x for x in files_under(root)}


@need_ps
@pytest.mark.parametrize("bad", ["C:\\", "C:\\Windows\\ai", "relative\\dir", "\\\\server\\share\\x"])
def test_workspace_refuses_unsafe_roots(bad):
    code, out, _ = ps(SHELLS[0], "pc_ai_workspace.ps1", "-Root", bad, "-Apply")
    assert code == 2 and "作れません" in out, out


@need_ps
def test_workspace_refuses_user_home():
    code, out, _ = ps(SHELLS[0], "pc_ai_workspace.ps1", "-Root", os.environ["USERPROFILE"], "-Apply")
    assert code == 2


# ---- run(通し) ----
def _fake_catalog(tmp_path: Path) -> Path:
    from autopilot.pcsetup import load_catalog
    cat = load_catalog()
    cat["items"] = [it for it in cat["items"] if it["kind"] != "tool" or it["id"] == "winget"]
    cat["items"].append({"id": "zz_fake", "name": "試験用", "kind": "tool", "stage": "T1", "required": True, "why": "試験",
                         "free_tier": "-", "minutes": 1, "needs": {"phone": False, "card": False, "admin": False},
                         "url": "https://example.invalid", "stop_at": "なし",
                         "detect": {"commands": ["zz-command-that-does-not-exist"]},
                         "install": {"method": "winget", "winget_id": "Zz.Fake"}})
    c = tmp_path / "catalog.json"
    c.write_text(json.dumps(cat, ensure_ascii=False), encoding="utf-8")
    return c


@need_ps
@pytest.mark.parametrize("shell", SHELLS, ids=lambda p: Path(p).stem)
def test_run_dry_run_and_no_writes(shell, tmp_path):
    root = tmp_path / "ws"
    code, out, err = ps(shell, "pc_ai_run.ps1", "-Root", root, "-NoScan", "-Catalog", _fake_catalog(tmp_path),
                        "-EnvScope", "Process", timeout=400)
    assert code == 0, out + err
    a, b, c = out.find("PC を見る"), out.find("道具の点検"), out.find("dry-run です")
    assert 0 <= a < b < c, out
    assert "Zz.Fake" in out and not root.exists()


@need_ps
@pytest.mark.parametrize("shell", SHELLS, ids=lambda p: Path(p).stem)
def test_run_apply_needs_yes_then_backup_workspace_install_in_order(shell, tmp_path):
    root = tmp_path / "ws"
    marker = tmp_path / "winget_called.txt"
    fake = tmp_path / "fakewinget.cmd"
    fake.write_text(f"@echo %*> \"{marker}\"\r\n@exit /b 0\r\n", encoding="ascii")
    cat = _fake_catalog(tmp_path)
    args = ["-Root", root, "-NoScan", "-Catalog", cat, "-WingetCommand", fake, "-EnvScope", "Process", "-Apply", "-MinFreeGB", "0"]
    code, out, _ = ps(shell, "pc_ai_run.ps1", *args, stdin="いいえ\n".encode("utf-8"), timeout=400)
    assert code == 1 and "止めました" in out
    assert not root.exists() and not marker.exists()

    env = dict(os.environ, ZZ_FAKE_API_KEY=SENTINEL)
    code, out, err = ps(shell, "pc_ai_run.ps1", *args, stdin="はい\n".encode("utf-8"), env=env, timeout=400)
    assert code == 0, out + err
    assert marker.exists() and "Zz.Fake" in marker.read_text(encoding="ascii", errors="replace")
    assert len(list((root / "_backup").iterdir())) == 1
    assert (root / ".claude" / "settings.json").exists() and (root / "state" / "state.json").exists()
    logs = list((root / "logs").glob("run_*.txt"))
    assert len(logs) == 1
    blob = "".join(p.read_text(encoding="utf-8-sig", errors="replace") for p in root.rglob("*") if p.is_file())
    assert SENTINEL not in blob and SENTINEL not in out
    i, j, k = out.find("控えました"), out.find("作りました"), out.find("[1/1] zz_fake")
    assert 0 <= i < j < k, out


@need_ps
def test_run_apply_stops_when_disk_is_short(tmp_path):
    code, out, _ = ps(SHELLS[0], "pc_ai_run.ps1", "-Root", tmp_path / "ws", "-NoScan", "-Catalog", _fake_catalog(tmp_path),
                      "-EnvScope", "Process", "-Apply", "-MinFreeGB", "999999", stdin="はい\n".encode("utf-8"), timeout=400)
    assert code == 5 and not (tmp_path / "ws").exists()


@need_ps
def test_doctor_only_accepts_comma_list_via_file(tmp_path):
    cat = _fake_catalog(tmp_path)
    code, out, _ = ps(SHELLS[0], "pc_ai_doctor.ps1", "-Json", "-Catalog", cat, "-Only", "zz_fake,winget", timeout=300)
    assert code == 0
    assert [p["id"] for p in json.loads(out)["plan"]] == ["zz_fake"]


@need_ps
def test_doctor_apply_stops_early_without_winget(tmp_path):
    cat = _fake_catalog(tmp_path)
    code, out, _ = ps(SHELLS[0], "pc_ai_doctor.ps1", "-Apply", "-Yes", "-Catalog", cat, "-Only", "zz_fake",
                      "-WingetCommand", "no-such-winget-xyz", "-StateDir", tmp_path / "st")
    assert code == 4 and "winget が見つかりません" in out
    assert not (tmp_path / "st").exists()


# ---- pack(USB の zip) ----
@need_ps
def test_pack_makes_allowlisted_zip_and_refuses_forbidden_words(tmp_path):
    code, out, err = ps(SHELLS[0], "pc_ai_pack.ps1", "-OutDir", tmp_path / "out")
    assert code == 0, out + err
    z = tmp_path / "out" / "ai-setup-kit.zip"
    names = set(zipfile.ZipFile(z).namelist())
    assert "START.md" in names and "scripts/pc_ai_run.ps1" in names and "templates/ai-setup/dot-claude/settings.json" in names
    assert not any(n.startswith(("src/autopilot/pc/", "src/ragkit", "eval/", "domain/", ".")) or n.endswith((".py", ".yaml", ".db"))
                   for n in names), names
    assert len(names) == 17
    assert (tmp_path / "out" / "ai-setup-kit.zip.sha256.txt").exists()
    # 2回目は前の zip を消さずに名前を変えて残す
    code, out, _ = ps(SHELLS[0], "pc_ai_pack.ps1", "-OutDir", tmp_path / "out")
    assert code == 0 and len(list((tmp_path / "out").glob("ai-setup-kit_old_*.zip"))) == 1
    # 禁止語があれば作らない(禁止語そのものはファイルに残らない)
    code, out, _ = ps(SHELLS[0], "pc_ai_pack.ps1", "-OutDir", tmp_path / "out2", "-ForbidWords", "Claude Code")
    assert code == 2 and not (tmp_path / "out2").exists()
