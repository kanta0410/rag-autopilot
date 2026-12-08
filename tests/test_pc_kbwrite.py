"""KB の形(設計 5章)。カード・索引・manifest・年表・骨組みは、書く口(Sink)だけを通る。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from pc_ast_rules import PC_DIR, check_source

from autopilot.pc.kbwrite import (
    card_filename,
    parse_card,
    render_card,
    render_timeline,
    strip_frontmatter,
    write_card,
    write_ingest_copy,
    write_manifest,
    write_skeleton,
)
from autopilot.pc.sink import Sink, SinkError

FORBIDDEN_NAME_CHARS = set('\\/:*?"<>|')


def make_card(**over):
    card = {
        "id": "c-0001",
        "title": "見積の条件",
        "source": "docs/見積.docx",
        "source_kind": "docx",
        "source_mtime": "2026-04-12",
        "topic": ["仕事/営業"],
        "kind": "fact",
        "by_me": "yes",
        "confidence": "mid",
        "created": "2026-12-12",
        "points": ["単価は 1 社 5 万円", "期限は 4 月末"],
        "about_me": ["営業の見積を自分で作る"],
        "quotes": ["単価は 5 万円とする。"],
    }
    card.update(over)
    return card


# ---- カード名


def test_card_name_replaces_windows_bad_chars():
    name = card_filename(make_card(title='見積:/\\*?"<>|書'), 1)
    assert not (FORBIDDEN_NAME_CHARS & set(name)), name
    assert name.endswith(".md")


def test_card_name_keeps_japanese_and_fullwidth_space():
    title = "見積　書 (最終)"
    name = card_filename(make_card(title=title), 1)
    assert name == f"20260412-0001 {title}.md"


def test_card_name_avoids_reserved_device_names():
    for title in ["CON", "nul.txt", "COM1"]:
        name = card_filename(make_card(title=title), 1)
        stem = name.split(".")[0].upper()
        assert stem not in {"CON", "NUL", "COM1"}, name
        assert name.startswith("20260412-0001 _"), name


def test_card_name_cuts_long_title_to_30_chars():
    title = "あ" * 50
    name = card_filename(make_card(title=title), 7)
    assert name == "20260412-0007 " + "あ" * 30 + ".md"


def test_card_name_uses_mtime_and_seq_format():
    assert card_filename(make_card(source_mtime="2026-01-05", title="題"), 42) == "20260105-0042 題.md"


def test_same_name_second_card_gets_suffix(tmp_path):
    kb = tmp_path / "my-kb"
    s = Sink(kb, tmp_path / "work")
    p1 = write_card(s, kb, make_card(), 1)
    p2 = write_card(s, kb, make_card(), 1)
    assert p1.name == "20260412-0001 見積の条件.md"
    assert p2.name == "20260412-0001 見積の条件 (2).md"
    assert p1 != p2 and p1.exists() and p2.exists()


# ---- 往復(render → parse)


def test_render_parse_roundtrip_keeps_main_fields():
    card = make_card()
    back = parse_card(render_card(card))
    for key in ["id", "title", "source", "source_kind", "source_mtime", "topic", "kind",
                "by_me", "confidence", "created", "points", "about_me", "quotes"]:
        assert back[key] == card[key], key


def test_roundtrip_with_colon_and_newline_in_title():
    title = "A: B\n改行の題"
    back = parse_card(render_card(make_card(title=title, source="x: y/z.md")))
    assert back["title"] == title
    assert back["source"] == "x: y/z.md"


def test_empty_sections_render_as_nashi_and_parse_back_empty():
    card = make_card(points=[], about_me=[], quotes=[])
    md = render_card(card)
    assert "## 本人について分かること\n- なし" in md
    back = parse_card(md)
    assert back["about_me"] == [] and back["quotes"] == []


def test_quote_is_cut_to_80_chars_in_body():
    long_q = "あいうえお" * 40
    md = render_card(make_card(quotes=[long_q]))
    quote_lines = [l for l in md.splitlines() if l.startswith("> ")]
    assert len(quote_lines) == 1
    assert len(quote_lines[0][2:]) <= 80


def test_render_has_template_order():
    md = render_card(make_card())
    assert md.startswith("---\n")
    i_title = md.index("# 見積の条件")
    i_points = md.index("## 要点")
    i_about = md.index("## 本人について分かること")
    i_quote = md.index("## 根拠")
    assert i_title < i_points < i_about < i_quote


# ---- 本文だけ取り出す


def test_strip_frontmatter_removes_head_and_keeps_body():
    md = render_card(make_card())
    body = strip_frontmatter(md)
    assert not body.startswith("---")
    assert "id:" not in body and "source_mtime:" not in body
    assert body.startswith("# 見積の条件")
    assert "## 要点" in body and "単価は 1 社 5 万円" in body


def test_strip_frontmatter_without_frontmatter_returns_same():
    assert strip_frontmatter("# 題\n本文\n") == "# 題\n本文\n"


# ---- 取り込みの写し


def test_ingest_copy_is_within_2000_and_has_no_template(tmp_path):
    kb, work = tmp_path / "my-kb", tmp_path / "work"
    s = Sink(kb, work)
    card = make_card(points=["長い文。" * 400], quotes=["引用。" * 60])
    p = write_ingest_copy(s, work, card, 1)
    assert p == work / "ingest" / "c-0001.md"
    text = p.read_text(encoding="utf-8")
    assert len(text) <= 2000
    assert text.startswith("# 見積の条件")
    for line in text.splitlines():
        assert not line.startswith(("id:", "source:", "source_kind:", "source_mtime:", "topic:", "---")), line


def test_ingest_copy_short_card_keeps_body(tmp_path):
    work = tmp_path / "work"
    s = Sink(tmp_path / "my-kb", work)
    text = write_ingest_copy(s, work, make_card(), 1).read_text(encoding="utf-8")
    assert "単価は 1 社 5 万円" in text and "営業の見積を自分で作る" in text


# ---- manifest


def test_manifest_has_no_body_sentences(tmp_path):
    kb = tmp_path / "my-kb"
    s = Sink(kb, tmp_path / "work")
    secret = "これは本文の秘密の文です。"
    rows = [{"id": "c-0001", "source": "docs/見積.docx", "sha256": "ab" * 32,
             "source_mtime": "2026-04-12", "file": "cards/20260412-0001 見積の条件.md",
             "body": secret, "points": [secret]}]
    p = write_manifest(s, kb, rows)
    assert p == kb / "_meta" / "manifest.jsonl"
    text = p.read_text(encoding="utf-8")
    assert secret not in text
    lines = [json.loads(l) for l in text.splitlines() if l.strip()]
    assert len(lines) == 1
    assert set(lines[0]) == {"id", "source", "sha256", "source_mtime", "file"}


# ---- 年表


def test_timeline_groups_by_month_newest_first():
    cards = [
        make_card(id="c-0001", title="三月の件", source_mtime="2026-03-01"),
        make_card(id="c-0002", title="四月初め", source_mtime="2026-04-02"),
        make_card(id="c-0003", title="四月半ば", source_mtime="2026-04-12"),
        make_card(id="c-0004", title="一月の件", source_mtime="2026-01-20"),
    ]
    md = render_timeline(cards)
    i_apr, i_mar, i_jan = md.index("## 2026-04"), md.index("## 2026-03"), md.index("## 2026-01")
    assert i_apr < i_mar < i_jan
    assert md.index("- [c-0003] 四月半ば") < md.index("- [c-0002] 四月初め")
    assert "- [c-0001] 三月の件" in md
    assert "- [c-0004] 一月の件" in md


# ---- 骨組み


def test_skeleton_writes_three_files(tmp_path):
    kb = tmp_path / "my-kb"
    s = Sink(kb, tmp_path / "work")
    write_skeleton(s, kb, {"created": "2026-12-08", "scope": ["文書", "デスクトップ"]})
    for name in ["README.md", "AGENTS.md", "CLAUDE.md"]:
        assert (kb / name).exists(), name


def test_skeleton_claude_md_points_to_agents(tmp_path):
    kb = tmp_path / "my-kb"
    s = Sink(kb, tmp_path / "work")
    write_skeleton(s, kb, {"created": "2026-12-08", "scope": []})
    assert (kb / "CLAUDE.md").read_text(encoding="utf-8").strip() == "@AGENTS.md"


def test_skeleton_readme_has_date_scope_and_delete_how(tmp_path):
    kb = tmp_path / "my-kb"
    s = Sink(kb, tmp_path / "work")
    write_skeleton(s, kb, {"created": "2026-12-08", "scope": ["文書", "デスクトップ"]})
    readme = (kb / "README.md").read_text(encoding="utf-8")
    assert "2026-12-08" in readme
    assert "文書" in readme and "デスクトップ" in readme
    assert "消" in readme


def test_skeleton_agents_has_the_rules(tmp_path):
    kb = tmp_path / "my-kb"
    s = Sink(kb, tmp_path / "work")
    write_skeleton(s, kb, {"created": "2026-12-08", "scope": []})
    agents = (kb / "AGENTS.md").read_text(encoding="utf-8")
    for word in ["core", "出典", "断", "個人情報"]:
        assert word in agents, word


# ---- 書く場所の決まり


def test_everything_is_written_only_inside_roots(tmp_path):
    kb, work = tmp_path / "kb", tmp_path / "work"
    s = Sink(kb, work)
    card = make_card()
    write_card(s, kb, card, 1)
    write_ingest_copy(s, work, card, 1)
    write_manifest(s, kb, [{"id": "c-0001", "source": "a", "sha256": "x", "source_mtime": "2026-04-12",
                            "file": "cards/a.md"}])
    write_skeleton(s, kb, {"created": "2026-12-08", "scope": []})
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert files
    for p in files:
        rp = p.resolve()
        assert rp.is_relative_to(kb.resolve()) or rp.is_relative_to(work.resolve()), p


def test_write_card_outside_root_is_refused(tmp_path):
    s = Sink(tmp_path / "kb", tmp_path / "work")
    with pytest.raises(SinkError):
        write_card(s, tmp_path / "elsewhere", make_card(), 1)


# ---- 読むだけ・書くだけの見張り


def test_kbwrite_passes_pc_ast_rules():
    src = (PC_DIR / "kbwrite.py").read_text(encoding="utf-8")
    assert check_source(src, "kbwrite.py") == []
