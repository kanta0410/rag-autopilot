"""下見(設計 3.6)。7 項目・send_list.txt・見積もり。"""
from __future__ import annotations

import pytest

from autopilot.pc import consent, preview
from autopilot.pc.sink import Sink


@pytest.fixture()
def env(tmp_path):
    work = tmp_path / "work"
    return Sink(work, tmp_path / "kb"), work


def _scan(n=3):
    return {"scope": [("文書", "C:/docs")],
            "top_folders": [(f"f{i}", 30 - i) for i in range(25)],
            "by_ext": {"md": 5, "docx": 2},
            "send": [{"path": f"C:/docs/{i}.md", "chars": 5000} for i in range(n)],
            "excluded": {"除外": 4, "要確認": 1, "重複": 2},
            "review_names": ["契約書メモ.docx"],
            "redactions": {"メール": 3, "電話": 1},
            "samples": ["あ" * 300, "見本2", "見本3", "見本4"],
            "profile_limits": {"quick": 150, "full": 1200}}


def test_estimate_quick_150x4000():
    e = preview.estimate_calls(150, 150 * 4000, "quick")
    assert e["calls"] == 40 and 39 <= e["calls"] <= 42
    assert e["minutes"] > 0


def test_estimate_uses_larger_of_files_and_chars():
    assert preview.estimate_calls(10, 300000, "quick")["calls"] == 10 + 8 + 12
    assert preview.estimate_calls(100, 1000, "quick")["calls"] == 10 + 8 + 12


def test_seven_sections_and_files(env):
    s, work = env
    text = preview.build_preview(s, work, _scan())
    for i in range(1, 8):
        assert f"## {i}." in text
    assert s.read_text(work / "preview.md") == text
    assert "〔推定〕" in text and "人の名前" in text and "会社名" in text
    assert "契約書メモ.docx" in text and "メール: 3" in text
    assert "f19:" in text and "f20:" not in text  # 上位 20
    assert "あ" * 200 in text and "あ" * 201 not in text
    assert "見本4" not in text  # 3 か所まで


def test_send_list_header_and_roundtrip(env):
    s, work = env
    preview.build_preview(s, work, _scan(2))
    raw = s.read_text(work / "send_list.txt")
    assert raw.startswith("#")
    assert consent.read_send_list(s, work) == ["C:/docs/0.md", "C:/docs/1.md"]


def test_empty_scan_ok(env):
    s, work = env
    text = preview.build_preview(s, work, {"send": []})
    assert "## 7." in text
