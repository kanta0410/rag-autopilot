"""T05: チャンク方針のエンジン。架空の資料（ひまわりポンプ HP-200）だけを使う。"""
import hashlib
import json

import pytest

from ragkit.chunk import OVERLAP_PREFIX, build_chunks_with_policy
from ragkit.chunk_policy import default_policy, effective, load_policy, validate_policy
from ragkit.extract import Block, ExtractedDoc, extract_pdf

# 取り込み前（T01 の rag-kit の chunk.py）で同じ架空 PDF から作ったチャンク（10個）の SHA-256
LEGACY_DIGEST = "8a45a75a942f8bfced1bd72df8b173b704edc9dd8c647777872239b972e1485f"
DEFAULT_YAML = """\
version: 1
name: explicit-default
default:
  unit: heading
  overlap_sentences: 1
  table: whole
  path_prefix: true
  merge_short_below: 0
"""
TABLE = "| 部品 | 数量 |\n|---|---|\n| ねじ | 4 |\n| 座金 | 8 |\n| 蓋 | 1 |"


def P(text, page=1):
    return Block("para", text, page)


def H(text, level=1, number=None, page=1):
    return Block("heading", text, page, level, number)


def doc_of(blocks, name="x_guide.pdf"):
    d = ExtractedDoc(name, "題名", "0", 3, "")
    d.blocks = blocks
    return d


def pol(default=None, by_doc_type=None):
    p = default_policy()
    p["default"].update(default or {})
    p["by_doc_type"] = by_doc_type or {}
    return p


def run(doc, domain, policy):
    return build_chunks_with_policy(doc, domain, "x", None, None, policy)


def legacy_rows(dom, pdf_dir, policy):
    rows = []
    for f in sorted(pdf_dir.glob("*.pdf")):
        doc = extract_pdf(f, header_margin=dom.header_margin, body_ratio=dom.body_font_ratio)
        for c in build_chunks_with_policy(doc, dom, f.stem[:6], None, None, policy):
            rows.append([c.chunk_id, c.page_start, c.page_end, c.body, c.search_text, c.part, c.section_path])
    return rows


def digest(rows):
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


def test_no_policy_equals_legacy_chunks(sample_pdf_dir, domain, tmp_path, monkeypatch):
    monkeypatch.delenv("RAGKIT_CHUNKING", raising=False)
    none_rows = legacy_rows(domain, sample_pdf_dir, load_policy())   # 方針なし
    assert len(none_rows) == 10 and digest(none_rows) == LEGACY_DIGEST
    f = tmp_path / "chunking.yaml"                                    # 既定を明示した方針
    f.write_text(DEFAULT_YAML, encoding="utf-8", newline="\n")
    assert digest(legacy_rows(domain, sample_pdf_dir, load_policy(f))) == LEGACY_DIGEST
    monkeypatch.setenv("RAGKIT_CHUNKING", str(f))                     # 環境変数経由
    assert load_policy()["name"] == "explicit-default"


def test_validate_rejects_unknown_keys_and_values():
    assert validate_policy({"version": 1, "default": {"unit": "heading", "max_chars": 800}}) == []
    bad = validate_policy({"bogus": 1, "default": {"unit": "sentence", "table": "half", "max_chars": 3,
                                                   "overlap_sentences": -1, "path_prefix": "yes", "x": 1},
                           "by_doc_type": {"台帳": {"unit": "row"}}})
    text = " ".join(bad)
    for needle in ("bogus", "default.unit", "default.table", "default.max_chars", "default.overlap_sentences",
                   "default.path_prefix", "default.x", "by_doc_type.台帳.unit"):
        assert needle in text, needle
    assert validate_policy([]) != []


def test_fixed_unit_respects_max_chars_and_overlap(domain):
    sents = [f"手順{i}を実施します。" for i in range(40)]
    doc = doc_of([P("".join(sents))])
    cs = run(doc, domain, pol({"unit": "fixed", "max_chars": 100, "overlap_sentences": 1}))
    assert len(cs) > 3
    ov = len(OVERLAP_PREFIX) + max(len(s) for s in sents)
    assert all(len(c.body) <= 100 + ov for c in cs)
    for a, b in zip(cs, cs[1:]):   # 次の塊の頭に、前の塊の最後の1文が重なる
        last = a.body.replace(OVERLAP_PREFIX, "").split("。")[-2] + "。"
        assert b.body.startswith(OVERLAP_PREFIX + last)
    cs0 = run(doc, domain, pol({"unit": "fixed", "max_chars": 100, "overlap_sentences": 0}))
    assert all(OVERLAP_PREFIX not in c.body for c in cs0)
    # 1文が上限を超えても、上限で切る（字は落とさない）
    cl = run(doc_of([P("あ" * 250)]), domain, pol({"unit": "fixed", "max_chars": 100, "overlap_sentences": 0}))
    assert [len(c.body) for c in cl] == [100, 100, 50]


def test_table_row_with_header_repeats_header_in_each_row_chunk(domain):
    doc = doc_of([H("部品表", 1, "1"), P("前置きです。"), Block("table", TABLE, 2)])
    cs = run(doc, domain, pol({"unit": "table_row", "table": "row_with_header"}))
    rows = [c for c in cs if c.has_table]
    assert len(rows) == 3
    for c, want in zip(rows, ("| ねじ | 4 |", "| 座金 | 8 |", "| 蓋 | 1 |")):
        assert c.body.startswith("| 部品 | 数量 |\n|---|---|\n") and c.body.endswith(want)
        assert c.page_start == 2
    assert any("前置き" in c.body and not c.has_table for c in cs)
    doc2 = doc_of([H("部品表", 1, "1"), Block("table", TABLE.replace("\n", "\r\n"), 2)])   # CRLF の表でも同じ
    assert len([c for c in run(doc2, domain, pol({"unit": "table_row"})) if c.has_table]) == 3


def test_table_whole_is_never_cut(domain):
    big = "| 部品 | 数量 |\n|---|---|\n" + "\n".join(f"| 部品{i} | {i} |" for i in range(60))
    doc = doc_of([H("部品表", 1, "1"), Block("table", big, 1)])
    cs = run(doc, domain, pol({"unit": "heading", "table": "whole", "max_chars": 100}))
    assert len(cs) == 1 and cs[0].body == big and cs[0].has_table


def test_qa_pair_keeps_question_and_answer_together(domain):
    qa = []
    for i in range(1, 5):
        qa += [P(f"Q{i}. 質問その{i}は何ですか。"), P(f"A{i}. " + "答えです。" * 30)]
    cs = run(doc_of([H("よくある質問", 1, "1")] + qa), domain, pol({"unit": "qa_pair", "max_chars": 80}))
    assert len(cs) == 4   # 答えが上限を超えても組は切らない
    for i, c in enumerate(cs, 1):
        assert c.body.splitlines()[0].startswith(f"Q{i}.") and f"A{i}." in c.body
    plain = run(doc_of([H("概要", 1, "1"), P("ただの文です。")]), domain, pol({"unit": "qa_pair"}))
    assert len(plain) == 1   # 質問の印が無ければ heading の切り方に戻る


def test_by_doc_type_overrides_default(domain):
    blocks = [H("お知らせ", 1, "1"), P("文です。" * 60)]
    p = pol({"max_chars": 100000}, {"通知": {"max_chars": 100}})
    assert effective(p, "通知", domain)["max_chars"] == 100
    assert effective(p, "ガイド", domain)["max_chars"] == 100000
    notice = run(doc_of(blocks, "02_notices.pdf"), domain, p)
    guide = run(doc_of(blocks, "01_pump_guide.pdf"), domain, p)
    assert notice[0].doc_type == "通知" and len(notice) > 1
    assert guide[0].doc_type == "ガイド" and len(guide) == 1


def test_merge_short_sections(domain):
    blocks = [H("長い章", 1, "1"), P("本文が十分にある節です。" * 10), H("短い節", 1, "2"), P("一行。"),
              H("次の章", 1, "3"), P("別の本文です。" * 10)]
    base = run(doc_of(blocks), domain, pol())
    merged = run(doc_of(blocks), domain, pol({"merge_short_below": 30}))
    assert len(base) == 3 and len(merged) == 2
    assert "短い節" in merged[0].body and "一行。" in merged[0].body


@pytest.mark.parametrize("p", [
    {"unit": "heading", "max_chars": 120},
    {"unit": "fixed", "max_chars": 120, "overlap_sentences": 0},
    {"unit": "page", "max_chars": 120, "overlap_sentences": 0},
    {"unit": "table_row", "table": "row_with_header", "max_chars": 120},
    {"unit": "qa_pair", "max_chars": 120},
    {"unit": "heading", "merge_short_below": 40, "path_prefix": False},
])
def test_every_source_char_is_in_some_chunk(domain, p):
    blocks = [H("概要", 1, "1"), P("これは概要の文です。" * 8, 1), H("部品", 2, "1.1", 2),
              Block("table", TABLE, 2), P("Q1. なぜですか。", 3), P("A1. 理由です。", 3),
              H("短", 1, "2", 3), P("おわり。", 3)]
    cs = run(doc_of(blocks), domain, pol(p))
    hay = "\n".join(c.body for c in cs).replace(OVERLAP_PREFIX, "")
    for b in blocks:
        if b.kind == "heading":
            assert any(b.text in c.body or b.text in c.search_text for c in cs), b.text
        elif b.kind == "table":
            for ln in b.text.splitlines():
                if not ln.startswith("|---"):
                    assert ln in hay, ln
        else:
            assert all(s in hay for s in b.text.split("。") if s), b.text


def test_page_range_is_kept_for_citation(domain):
    blocks = [H("概要", 1, "1", 1), P("一ページ目の文です。", 1), P("二ページ目の文です。", 2), P("三ページ目の文です。", 3)]
    cs = run(doc_of(blocks), domain, pol())
    assert (cs[0].page_start, cs[0].page_end) == (1, 3)
    pc = run(doc_of(blocks), domain, pol({"unit": "page"}))
    assert [(c.page_start, c.page_end) for c in pc] == [(1, 1), (2, 2), (3, 3)]
    assert [c.section_path.rsplit(" > ", 1)[-1] for c in pc] == ["p.1", "p.2", "p.3"]
    fx = run(doc_of(blocks), domain, pol({"unit": "fixed", "max_chars": 20, "overlap_sentences": 0}))
    assert min(c.page_start for c in fx) == 1 and max(c.page_end for c in fx) == 3
