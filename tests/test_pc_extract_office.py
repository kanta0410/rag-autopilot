"""Office(docx・pptx・xlsx)を標準ライブラリだけで読む(設計 1章・3.2・5章)。作りものだけを使う。"""
from __future__ import annotations

import copy
import zipfile
from pathlib import Path

import pytest

from make_pc_home import make_docx, make_pptx, make_xlsx, snapshot
from pc_ast_rules import check_pc_package

from autopilot.pc import extract_office as eo
from autopilot.pc import safe_fs
from autopilot.pc.extract_office import BadOffice, TooLarge, author_of, extract_office


def test_contract_constants():
    assert eo.MAX_UNZIPPED == 50 * 1024 * 1024
    assert issubclass(TooLarge, ValueError) and issubclass(BadOffice, ValueError)


# ---- 本文
def test_docx_text(tmp_path):
    p = make_docx(tmp_path / "デスクトップ 資料" / "見積 (最終).docx", ["見積の考え方", "小さく試す", "Second line"])
    r = extract_office(p)
    assert r["kind"] == "docx"
    assert r["text"].splitlines() == ["見積の考え方", "小さく試す", "Second line"]
    assert r["author"] == "テスト 太郎"
    assert r["parts"] >= 1


def test_docx_table_tab_separated(tmp_path):
    doc = ('<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
           "<w:p><w:r><w:t>前文</w:t></w:r></w:p>"
           "<w:tbl><w:tr><w:tc><w:p><w:r><w:t>月</w:t></w:r></w:p></w:tc>"
           "<w:tc><w:p><w:r><w:t>売上</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
           "<w:p><w:r><w:t>後文</w:t></w:r></w:p></w:body></w:document>")
    p = tmp_path / "表 あり.docx"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", doc.encode("utf-8"))
    r = extract_office(p)
    assert r["text"].splitlines() == ["前文", "月\t売上", "後文"]
    assert r["author"] is None


def test_pptx_slide_order_and_headings(tmp_path):
    slides = [[f"スライド{i}の本文"] for i in range(1, 12)]
    p = make_pptx(tmp_path / "仕事 資料" / "提案 2026.pptx", slides)
    r = extract_office(p)
    assert r["kind"] == "pptx" and r["parts"] == 11
    t = r["text"]
    # slide10・11 が slide2 より前に来ない(数の順)
    pos = [t.index(f"## スライド {i}") for i in range(1, 12)]
    assert pos == sorted(pos)
    assert "スライド10の本文" in t and "スライド2の本文" in t
    assert t.index("スライド2の本文") < t.index("スライド10の本文")


def test_xlsx_values_incl_numbers(tmp_path):
    p = make_xlsx(tmp_path / "仕事 資料" / "売上 表.xlsx", [["月", "売上"], ["4月", 120], ["5月", 150.5]])
    r = extract_office(p)
    assert r["kind"] == "xlsx"
    lines = r["text"].splitlines()
    assert lines[0] == "## シート 1"
    assert lines[1:] == ["月\t売上", "4月\t120", "5月\t150.5"]
    assert r["author"] == "テスト 太郎"


def test_xlsx_inline_string_and_gap(tmp_path):
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    sheet = (f'<worksheet {ns}><sheetData><row r="1">'
             '<c r="A1" t="inlineStr"><is><t>あ</t></is></c><c r="C1"><v>7</v></c></row></sheetData></worksheet>')
    p = tmp_path / "inline.xlsx"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml", sheet.encode("utf-8"))
        z.writestr("xl/worksheets/sheet2.xml", sheet.replace("あ", "い").encode("utf-8"))
    r = extract_office(p)
    assert "あ\t\t7" in r["text"]
    assert "## シート 2" in r["text"] and "い\t\t7" in r["text"]
    assert r["parts"] == 2


def test_author_none_and_author_of(tmp_path):
    p = make_docx(tmp_path / "a.docx", ["x"], author=None)
    assert extract_office(p)["author"] is None
    assert author_of(p) is None
    q = make_pptx(tmp_path / "b c.pptx", [["x"]], author="著者 花子")
    assert author_of(q) == "著者 花子"


def test_max_chars(tmp_path):
    p = make_docx(tmp_path / "long.docx", ["あ" * 100, "い" * 100])
    r = extract_office(p, max_chars=30)
    assert len(r["text"]) == 30


def test_unsupported_ext(tmp_path):
    p = tmp_path / "a.txt"
    p.write_bytes(b"x")
    with pytest.raises(BadOffice):
        extract_office(p)


# ---- 大きさ・壊れ
def _big_docx(path: Path, size: int) -> Path:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", bytes(size))
    return path


def test_too_large_default(tmp_path):
    p = _big_docx(tmp_path / "巨大 ファイル.docx", eo.MAX_UNZIPPED + 1024)
    assert p.stat().st_size < 1024 * 1024  # 圧縮後は小さい
    with pytest.raises(TooLarge):
        extract_office(p)


def test_too_large_small_limit(tmp_path):
    p = make_docx(tmp_path / "a.docx", ["あ" * 500])
    with pytest.raises(TooLarge):
        extract_office(p, max_unzipped=100)
    assert extract_office(p)["text"]


def test_too_large_by_actual_bytes(tmp_path, monkeypatch):
    """宣言(file_size)が小さくても、実際に読んだバイトで止まる。"""
    p = make_docx(tmp_path / "a.docx", ["あ" * 500])
    real = zipfile.ZipFile.infolist

    def fake(self):
        out = []
        for zi in real(self):
            c = copy.copy(zi)
            c.file_size = 1
            out.append(c)
        return out

    monkeypatch.setattr(zipfile.ZipFile, "infolist", fake)
    with pytest.raises(TooLarge):
        extract_office(p, max_unzipped=200)


def test_broken_zip(tmp_path):
    p = tmp_path / "壊れ.docx"
    p.write_bytes(b"this is not a zip" * 10)
    with pytest.raises(BadOffice):
        extract_office(p)
    with pytest.raises(BadOffice):
        author_of(p)


def test_broken_xml(tmp_path):
    p = tmp_path / "xml壊れ.docx"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", b"<w:document><unclosed>")
    with pytest.raises(BadOffice):
        extract_office(p)


def test_missing_main_part(tmp_path):
    p = tmp_path / "空.docx"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("other.txt", b"x")
    with pytest.raises(BadOffice):
        extract_office(p)


# ---- 読むだけ
def test_only_open_ro_and_snapshot(tmp_path):
    base = tmp_path / "家 一"
    paths = [
        make_docx(base / "見積 (最終).docx", ["見積"]),
        make_pptx(base / "提案 2026.pptx", [["提案"]]),
        make_xlsx(base / "売上 表.xlsx", [["月", 1]]),
    ]
    before = snapshot(base)
    safe_fs.OPEN_LOG.clear()
    for p in paths:
        extract_office(p)
        author_of(p)
    after = snapshot(base)
    assert before == after
    for p in paths:
        assert str(p) in safe_fs.OPEN_LOG


def test_ast_rules_clean():
    hits = [h for h in check_pc_package() if h.startswith("extract_office.py")]
    assert hits == [], hits
