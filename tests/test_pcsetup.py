"""Auto PC Setup(docs/AUTO_PC_SETUP.md): カタログ・doctor の dry-run・キーの扱い・Chrome の台本の止め場所。"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from autopilot.pcsetup import STAGE_ORDER, load_catalog, report_markdown, summarize, validate
from autopilot.pcsetup.__main__ import main as pcsetup_main

ROOT = Path(__file__).resolve().parents[1]
DOCTOR = ROOT / "scripts" / "pc_ai_doctor.ps1"
ENVPS = ROOT / "scripts" / "pc_ai_env.ps1"
RUNBOOK = ROOT / "docs" / "AUTO_PC_SETUP_CHROME.md"
SHELLS = [x for x in (shutil.which("pwsh"), shutil.which("powershell")) if x]


@pytest.fixture(scope="module")
def cat():
    return load_catalog()


def _ids(cat, kind=None):
    return [it["id"] for it in cat["items"] if kind is None or it["kind"] == kind]


# ---- カタログ ----
def test_catalog_is_valid(cat):
    assert validate(cat) == []


def test_catalog_has_the_minimum_tools_and_accounts(cat):
    ids = set(_ids(cat))
    assert {"git", "gh", "uv", "python", "node", "vscode", "cursor", "claude_code", "wt", "wsl", "docker", "ollama", "lmstudio"} <= ids
    assert {"github_account", "claude_account", "gemini_api", "openai_api", "huggingface", "vercel", "kaggle", "colab", "miro", "notion"} <= ids
    req = {it["id"]: it["required"] for it in cat["items"]}
    for opt in ("wsl", "docker", "ollama", "lmstudio", "openai_api", "notion"):
        assert req[opt] is False, opt          # 任意扱い
    for must in ("git", "gh", "uv", "python", "node", "claude_code", "github_account", "claude_account"):
        assert req[must] is True, must


def test_every_item_says_why_free_minutes_needs_url_and_stop(cat):
    for it in cat["items"]:
        assert it["why"] and it["free_tier"] and it["stop_at"], it["id"]
        assert it["url"].startswith("https://"), it["id"]
        assert set(it["needs"]) >= {"phone", "card", "admin"}, it["id"]


def test_claude_account_needs_card_and_anthropic_key_is_never_set(cat):
    by = {it["id"]: it for it in cat["items"]}
    assert by["claude_account"]["needs"]["card"] is True
    rules = cat["env_rules"]
    assert "ANTHROPIC_API_KEY" in rules["never_set"]
    assert "ANTHROPIC_API_KEY" not in rules["allowed_names"]
    assert any(".env" in w for w in rules["where"])


def test_validate_catches_bad_entries(cat):
    bad = copy.deepcopy(cat)
    by = {it["id"]: it for it in bad["items"]}
    by["git"]["install"] = {"method": "shell", "command": "rm -rf /"}         # 知らない入れ方
    by["github_account"]["stop_at"] = "最後まで進める"                        # 止めない
    by["gemini_api"]["env_vars"] = ["ANTHROPIC_API_KEY"]                       # 入れてはいけない名前
    by["node"]["detect"] = {"probe": "run_anything"}                           # スクリプトに無い probe
    by["uv"]["install"] = {"method": "winget", "winget_id": "x; Remove-Item C:\\"}
    by["colab"]["url"] = "http://colab.example"
    probs = "\n".join(validate(bad))
    for needle in ("git: install.method", "github_account: stop_at", "gemini_api: env_vars", "node: probe",
                   "uv: winget_id", "colab: url"):
        assert needle in probs, needle


def test_no_customer_or_personal_data_in_new_files():
    email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
    for p in (ROOT / "src" / "autopilot" / "pcsetup" / "catalog.json", DOCTOR, ENVPS, RUNBOOK,
              ROOT / "docs" / "AUTO_PC_SETUP.md"):
        text = p.read_text(encoding="utf-8-sig")
        assert not email.search(text), p.name
        assert not re.search(r"株式会社|有限会社|社長様", text), p.name


# ---- doctor の結果のまとめ(Python) ----
def _fake_doctor(cat, missing=(), unknown=()):
    return {"items": [{"id": i, "status": "missing" if i in missing else "unknown" if i in unknown else "ok"}
                      for i in _ids(cat)]}


def test_summarize_counts_required_only_by_default(cat):
    d = _fake_doctor(cat, missing=("git", "cursor", "kaggle"), unknown=("colab",))
    sm = summarize(d, cat)
    assert sm["stages"]["T1"]["todo"] == ["git"]                      # cursor は任意なので数えない
    assert sm["stages"]["T2"]["todo"] == ["kaggle"] and sm["stages"]["T2"]["unknown"] == ["colab"]
    by = {it["id"]: it for it in cat["items"]}
    assert sm["minutes"] == by["git"]["minutes"] + by["kaggle"]["minutes"] + by["colab"]["minutes"]
    assert sm["missing_required"] == ["git", "kaggle"]
    sm2 = summarize(d, cat, include_optional=True)
    assert "cursor" in sm2["stages"]["T1"]["todo"]


def test_fresh_pc_required_total_is_in_one_day(cat):
    d = _fake_doctor(cat, missing=_ids(cat))
    sm = summarize(d, cat)
    assert 60 <= sm["minutes"] <= 240                                  # 必須だけで 1〜4 時間〔推定〕
    md = report_markdown(d, cat)
    for s in STAGE_ORDER:
        assert f"| {s}" in md


def test_cli_check_and_report(tmp_path, cat, capsys):
    assert pcsetup_main(["check"]) == 0
    f = tmp_path / "doctor.json"
    f.write_bytes(b"\xef\xbb\xbf" + json.dumps(_fake_doctor(cat, missing=("gh",))).encode("utf-8"))  # BOM つきも読む
    assert pcsetup_main(["report", str(f)]) == 0
    out = capsys.readouterr().out
    assert "gh" in out and "必須で無いもの" in out
    assert pcsetup_main([]) == 1


# ---- PowerShell の doctor(dry-run) ----
def _run(shell, script, *args, env=None):
    return subprocess.run([shell, "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script), *args],
                          capture_output=True, env=env, timeout=240)


@pytest.mark.skipif(not SHELLS, reason="PowerShell が無い")
def test_doctor_dry_run_json_lists_all_items_and_never_prints_values(tmp_path, cat):
    shell = SHELLS[0]
    marker = tmp_path / "winget_called.txt"
    fake = tmp_path / "fakewinget.cmd"
    fake.write_text(f"@echo called> \"{marker}\"\r\n", encoding="ascii")
    env = dict(os.environ)
    sentinel = "sentinel-value-must-not-leak-7731"
    env["GEMINI_API_KEY"] = sentinel
    env["MIRO_ACCESS_TOKEN"] = sentinel
    r = _run(shell, DOCTOR, "-Json", "-IncludeOptional", "-WingetCommand", str(fake), "-StateDir", str(tmp_path / "st"), env=env)
    out = r.stdout.decode("utf-8-sig", errors="replace")
    assert r.returncode == 0, out + r.stderr.decode("utf-8", errors="replace")
    assert sentinel not in out and sentinel not in r.stderr.decode("utf-8", errors="replace")
    data = json.loads(out)
    got = {x["id"]: x["status"] for x in data["items"]}
    assert set(got) == set(_ids(cat))
    assert got["gemini_api"] == "ok" and got["miro"] == "ok"          # 有無だけは分かる
    assert got["colab"] == "unknown"
    assert all(s in ("ok", "missing", "unknown") for s in got.values())
    assert not marker.exists()                                         # dry-run では winget を呼ばない
    assert not (tmp_path / "st").exists()                              # dry-run では何も書かない
    for p in data["plan"]:
        assert p["method"] in ("winget", "uv_python", "claude_script", "npm_global", "uv_tool")


@pytest.mark.skipif(not SHELLS, reason="PowerShell が無い")
def test_doctor_human_output_is_dry_run_by_default(tmp_path):
    r = _run(SHELLS[0], DOCTOR, "-StateDir", str(tmp_path / "st"))
    out = r.stdout.decode("utf-8", errors="replace")
    assert r.returncode == 0
    assert "道具" in out and "アカウント" in out
    assert ("dry-run" in out) or ("入れる道具はありません" in out)


@pytest.mark.skipif(not SHELLS, reason="PowerShell が無い")
def test_doctor_apply_without_yes_installs_nothing(tmp_path):
    marker = tmp_path / "winget_called.txt"
    fake = tmp_path / "fakewinget.cmd"
    fake.write_text(f"@echo called> \"{marker}\"\r\n", encoding="ascii")
    # -Only で必ず計画に載るよう、無い道具の id を1つ選ぶ代わりに、存在しないカタログの道具を足したカタログを使う
    cat = load_catalog()
    cat["items"].append({"id": "zz_fake", "name": "試験用", "kind": "tool", "stage": "T1", "required": True, "why": "試験",
                         "free_tier": "-", "minutes": 1, "needs": {"phone": False, "card": False, "admin": False},
                         "url": "https://example.invalid", "stop_at": "なし",
                         "detect": {"commands": ["zz-command-that-does-not-exist"]},
                         "install": {"method": "winget", "winget_id": "Zz.Fake"}})
    c = tmp_path / "catalog.json"
    c.write_text(json.dumps(cat, ensure_ascii=False), encoding="utf-8")
    r = subprocess.run([SHELLS[0], "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(DOCTOR), "-Apply", "-Only", "zz_fake",
                        "-Catalog", str(c), "-WingetCommand", str(fake), "-StateDir", str(tmp_path / "st")],
                       input="いいえ\n".encode("utf-8"), capture_output=True, timeout=240)
    out = r.stdout.decode("utf-8", errors="replace")
    assert "Zz.Fake" in out                                           # 計画は見せる
    assert r.returncode == 1, out                                     # はい でなければ止まる
    assert not marker.exists()


# ---- キーを入れるスクリプト ----
def test_env_script_hides_input_and_refuses_anthropic_key():
    text = ENVPS.read_text(encoding="utf-8-sig")
    assert "-AsSecureString" in text and "ZeroFreeBSTR" in text
    assert "'User'" in text
    assert not re.search(r"Write-(Host|Output)[^\n]*\$plain", text)   # 値を画面に出さない
    assert "never_set" in text


@pytest.mark.skipif(not SHELLS, reason="PowerShell が無い")
def test_env_script_rejects_names(tmp_path):
    for name in ("ANTHROPIC_API_KEY", "SOME_RANDOM_NAME"):
        r = _run(SHELLS[0], ENVPS, "-Name", name)
        assert r.returncode == 1, name


# ---- Chrome の台本 ----
def test_runbook_covers_every_account_and_stops_each_section(cat):
    text = RUNBOOK.read_text(encoding="utf-8")
    for i in _ids(cat, "account"):
        assert f"`{i}`" in text, i
    sections = re.split(r"\n### ", text.split("## 2. 台本", 1)[1])[1:]
    assert len(sections) >= 10
    for s in sections:
        assert "**止める**" in s, s.splitlines()[0]
    for rule in ("パスワード", "カード番号", "確認コード", "Authorize", "画面を見ない", "買わない"):
        assert rule in text, rule


def test_doc_and_readme_entry():
    doc = (ROOT / "docs" / "AUTO_PC_SETUP.md").read_text(encoding="utf-8")
    for w in ("当日の流れ", "止まる所", "ANTHROPIC_API_KEY", "-Apply", "〔推定"):
        assert w in doc, w
    assert "docs/AUTO_PC_SETUP.md" in (ROOT / "README.md").read_text(encoding="utf-8")
