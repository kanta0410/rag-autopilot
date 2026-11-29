"""取り込みの後片づけの検査: 個人の資料・質問・設定が混ざっていないこと。"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SELF = Path(__file__).resolve()
SKIP_DIRS = {".git", ".venv", ".pytest_cache", "__pycache__", ".autopilot", "work", "data"}
BOM = b"\xef\xbb\xbf"


def _files(*, under: tuple[str, ...] = ()):
    """ROOT 以下のファイル（SKIP_DIRS は除く）。under を指定すると、その下だけ。"""
    bases = [ROOT / u for u in under] if under else [ROOT]
    for base in bases:
        if not base.exists():
            continue
        for p in base.rglob("*"):
            if p.is_file() and not (set(p.relative_to(ROOT).parts) & SKIP_DIRS):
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


def test_no_private_artifacts():
    shipped = _shipped()
    if shipped is None:
        pytest.skip("git の外のコピー（配る物かどうかは git が決める）")
    assert [x for x in shipped if x.startswith("data/")] == [], "data/ は写さない"
    for private in ("eval/questions.jsonl", "eval/cycles.jsonl", "domain/domain.yaml"):
        assert private not in shipped, private
    assert [x for x in shipped if x.endswith(".db")] == [], "*.db は写さない"
    assert [x for x in shipped if re.fullmatch(r"eval/_qgen_.*\.py", x)] == []


def test_scripts_keep_bom():
    scripts = sorted((ROOT / "scripts").glob("*.ps1"))
    assert scripts, "ps1 が 1本もない"
    for s in scripts:
        assert s.read_bytes()[:3] == BOM, f"BOM がない: {s.name}"


def test_gitattributes_pins_line_endings():
    text = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "*.sh text eol=lf" in text
    assert "*.ps1 text eol=crlf" in text
    assert "*.py text eol=lf" in text
    assert "*.pdf binary" in text


def test_license_not_copied():
    lic = ROOT / "LICENSE"
    if not lic.exists():
        return
    text = lic.read_text(encoding="utf-8", errors="ignore")
    assert "MIT License" not in text, "rag-kit の MIT の写しになっている"
    assert "再配布" in text, "再配布不可の文がない"


_USER_PATH = re.compile(r"C:\\Users\\|/home/|/Users/")


def test_no_user_paths_in_sources():
    hits = []
    for p in _files(under=("src", "eval", "scripts", "tests")):
        if p.resolve() == SELF or p.suffix not in {".py", ".ps1", ".md", ".yaml", ".jsonl", ".toml", ".txt"}:
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        if _USER_PATH.search(text):
            hits.append(str(p.relative_to(ROOT)))
    assert hits == [], f"利用者のパスが残っている: {hits}"
