"""配っても困らない状態かを機械で見張る（個人名・メール・利用者のパス・push・ライセンス・依存の表示）。"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SELF = Path(__file__).resolve()
SKIP_DIRS = {".git", ".venv", ".pytest_cache", "__pycache__", "venv", ".autopilot", "work", "data"}
BINARY = {".pdf", ".db", ".pyc", ".png", ".jpg", ".jpeg", ".gif", ".ico", ".sqlite", ".zip", ".whl", ".gz", ".mp3", ".wav"}
# 利用者の名前は、このテストのファイルに書かない。ホームのフォルダ名を実行時に取って照らす。
HOME_NAME = Path.home().name


def _files(under: tuple[str, ...] = ()):
    bases = [ROOT / u for u in under] if under else [ROOT]
    for base in bases:
        if not base.exists():
            continue
        for p in base.rglob("*"):
            rel = p.relative_to(ROOT).parts
            if p.is_file() and not (set(rel) & SKIP_DIRS) and p.suffix.lower() not in BINARY:
                yield p


def _shipped():
    """git に入るファイルの相対パス（追跡中 + 無視されていない未追跡）。git の外のコピーなら None。

    使い込んだフォルダ（data/docs・.autopilot・domain/domain.yaml・*.db がある）でも、S7 の pytest が通るように、
    「配る物」の検査は git が数えるものだけを見る。
    """
    import subprocess
    if not (ROOT / ".git").exists():
        return None
    r = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8")
    return [x for x in r.stdout.splitlines() if x] if r.returncode == 0 else None


def _text(p: Path) -> str:
    return p.read_text(encoding="utf-8", errors="ignore")


_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# 文字クラス [U] [h] は、このファイル自身が見張りに引っかからないための書き方
_USER_PATH = re.compile(r"C:\\[U]sers\\[A-Za-z0-9._-]+|/[h]ome/[A-Za-z0-9._-]+|/[U]sers/[A-Za-z0-9._-]+")


def test_no_personal_names_emails_or_home_paths():
    hits = []
    for p in _files():
        if p.resolve() == SELF:
            continue
        text = _text(p)
        rel = str(p.relative_to(ROOT))
        if _EMAIL.search(text):
            hits.append(f"メール: {rel}")
        if _USER_PATH.search(text):
            hits.append(f"利用者のパス: {rel}")
        if len(HOME_NAME) >= 3 and HOME_NAME.lower() in text.lower():
            hits.append(f"利用者の名前: {rel}")
    assert hits == [], hits


def test_no_push_or_remote_in_code():
    pat = re.compile(r"git\s+push|remote\s+add", re.IGNORECASE)
    hits = [str(p.relative_to(ROOT)) for p in _files(("src", "scripts")) if pat.search(_text(p))]
    assert hits == [], hits


def test_generic_code_has_no_domain_terms():
    # 架空の例（domain/example.yaml と tests/fixtures の PDF 作成が使うもの）以外の型番を書かない
    example_text = _text(ROOT / "domain" / "example.yaml") + "".join(
        _text(p) for p in (ROOT / "tests" / "fixtures").glob("*.py")
    )
    allowed = set(re.findall(r"[A-Z]{1,6}-\d{2,4}", example_text))
    code = re.compile(r"\b[A-Z]{1,6}-\d{2,4}\b")
    company = re.compile(r"株式会社|有限会社|\bInc\.|\bCo\., ?Ltd|\bLLC\b")
    hits = []
    for p in _files(("src/autopilot", "src/autopilot/prompts")):
        text = _text(p)
        for m in code.findall(text):
            if m not in allowed:
                hits.append(f"{p.relative_to(ROOT)}: {m}")
        if company.search(text):
            hits.append(f"社名らしい語: {p.relative_to(ROOT)}")
    assert hits == [], hits


def test_gitignore_covers_private_outputs():
    lines = {ln.strip() for ln in _text(ROOT / ".gitignore").splitlines()}
    for pattern in [
        "data/",
        ".autopilot/",
        "work/",
        "autopilot.yaml",
        "domain/domain.yaml",
        "eval/questions.dev.jsonl",
    ]:
        assert pattern in lines, f".gitignore に無い: {pattern}"


def test_no_noncommercial_datasets_bundled():
    nc = re.compile(r"CC[- ]BY[- ]NC|non-?commercial", re.IGNORECASE)
    # 設計の文書は「入れてはいけない」と書くので除く。コード・設定・データ置き場を見る
    hits = [
        str(p.relative_to(ROOT))
        for p in _files(("src", "scripts", "domain", "eval", "tests"))
        if p != SELF and nc.search(_text(p))
    ]
    assert hits == [], f"非商用のデータの表示がある: {hits}"
    shipped = _shipped()
    assert shipped is None or [x for x in shipped if x.startswith("data/")] == [], "data/ は入れない"


def test_license_is_proprietary_no_redistribution():
    lic = _text(ROOT / "LICENSE")
    assert "再配布" in lic
    assert "MIT" not in lic
    pyproject = _text(ROOT / "pyproject.toml")
    assert "MIT" not in pyproject


def test_third_party_still_lists_dependency_licenses():
    text = _text(ROOT / "THIRD_PARTY.md")
    assert "MIT" in text
    assert "Apache-2.0" in text


def _requirement_names(path: Path) -> list[str]:
    names = []
    for ln in _text(path).splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#") or ln.startswith("-r"):
            continue
        m = re.match(r"[A-Za-z0-9_.-]+", ln)
        if m:
            names.append(m.group(0))
    return names


def test_third_party_lists_every_requirement():
    text = _text(ROOT / "THIRD_PARTY.md").lower()
    names = _requirement_names(ROOT / "requirements.txt") + _requirement_names(ROOT / "requirements-dev.txt")
    missing = [n for n in names if n.lower() not in text]
    assert missing == [], f"THIRD_PARTY.md に無い依存: {missing}"


def test_no_api_key_usage_in_code():
    read = re.compile(
        r"(environ|getenv)\s*[\(\[]\s*[\"']ANTHROPIC_API_KEY[\"']"
        r"|[\"']ANTHROPIC_API_KEY[\"']\s*\]\s*\.?"
    )
    hits = [str(p.relative_to(ROOT)) for p in _files(("src",)) if read.search(_text(p))]
    assert hits == [], f"ANTHROPIC_API_KEY を読むコードがある: {hits}"


def test_pc_has_no_network_or_upload_code():
    """PC の KB(設計 3.7): 送信・アップロード・計測の送り先のコードを持たない。LLM は LLMPool だけ。"""
    pat = re.compile(r"^\s*(import|from)\s+(requests|httpx|urllib\.request|urllib3|http\.client|socket|smtplib|"
                     r"ftplib|aiohttp|boto3|google\.cloud)\b|urlopen\(|git\s+push", re.MULTILINE)
    files = list((ROOT / "src" / "autopilot" / "pc").glob("*.py")) + [ROOT / "src" / "autopilot" / "cli_pc.py"]
    files += [ROOT / "scripts" / "pc.ps1"]
    hits = [str(p.relative_to(ROOT)) for p in files if p.exists() and pat.search(_text(p))]
    assert hits == [], hits
