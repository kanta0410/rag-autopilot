"""取り込み（PDF → ブロック）とチャンク（見出し・表・分割・メタデータ）。"""
import json

from ragkit.chunk import OVERLAP_PREFIX, build_chunks, split_blocks
from ragkit.extract import Block, ExtractedDoc, extract_pdf


def chunks_of(db):
    return [dict(r) for r in db.execute("SELECT * FROM chunks ORDER BY id")]


def test_ingest_counts(db):
    n_doc = db.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
    assert n_doc == 2
    assert db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] >= 8
    assert db.execute("SELECT COUNT(*) FROM vec_chunks").fetchone()[0] == db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    assert db.execute("SELECT value FROM meta WHERE key='dim'").fetchone()[0] == "256"


def test_document_number_and_rev(db):
    d = {r["file_name"]: (r["doc_no"], r["rev"]) for r in db.execute("SELECT * FROM documents")}
    assert d["01_pump_guide.pdf"] == ("DOC-HP-001", "Rev.1.0")
    assert d["02_notices.pdf"] == ("DOC-HP-002", "Rev.1.0")


def test_split_by_headings_with_path_and_pages(db):
    cs = {c["heading"]: c for c in chunks_of(db) if c["part"] is None}
    c = cs["F-101 吸込み圧低下"]
    assert c["heading_no"] == "2.1" and c["page_start"] == c["page_end"] == 2
    assert c["section_path"].endswith("2. 異常表示 > 2.1 F-101 吸込み圧低下")
    assert c["doc_type"] == "ガイド" and c["doc_no"] == "DOC-HP-001"
    assert "F-205" not in c["body"]          # 別の節は混ざらない


def test_table_is_one_chunk_and_not_cut(db):
    c = next(c for c in chunks_of(db) if "締め付けトルク" in c["heading"])
    assert c["has_table"] == 1
    lines = [ln for ln in c["body"].splitlines() if ln.startswith("|") and not ln.startswith("|---")]
    assert len(lines) == 3                    # 見出し行 + 2行。全部同じ1チャンクにある
    assert len({ln.count("|") for ln in lines}) == 1
    assert "6.5" in c["body"] and "4.0" in c["body"]


def test_long_section_split_at_paragraphs_with_overlap(db, domain):
    parts = [c for c in chunks_of(db) if "フィルター交換" in c["heading"]]
    assert [p["part"] for p in parts] == ["1/2", "2/2"]
    assert len(parts[0]["body"]) <= domain.max_chunk_chars + 100      # 上限 + 重ねの1文
    assert parts[1]["body"].startswith(OVERLAP_PREFIX)                 # 前の続きの1文が重なる
    assert parts[0]["body"].count("\n") >= 1                           # 段落の境目で切れている


def test_codes_extracted_by_regex_and_alias(db):
    rows = db.execute("SELECT c.heading, cc.code, cc.kind FROM chunk_codes cc JOIN chunks c ON c.id=cc.id").fetchall()
    codes = {(r["heading"], r["code"], r["kind"]) for r in rows}
    assert ("F-101 吸込み圧低下", "F-101", "error") in codes
    assert any(r["code"] == "DOC-HP-001" and r["kind"] == "doc" for r in rows)
    assert not any(r["code"] == "HP-001" for r in rows)                # DOC-HP-001 の一部を型番と誤認しない
    assert db.execute("SELECT code FROM aliases WHERE alias='赤ランプ'").fetchone()[0] == "F-101"


def test_primary_code_for_notice(db):
    r = db.execute("SELECT primary_code, doc_type FROM chunks WHERE heading LIKE 'NT-2026-001%'").fetchone()
    assert r["primary_code"] == "NT-2026-001" and r["doc_type"] == "通知"
    # NT-2026-002 は台帳に名前だけ（本文のチャンクは無い）
    assert db.execute("SELECT COUNT(*) FROM chunks WHERE primary_code='NT-2026-002'").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM chunk_codes WHERE code='NT-2026-002'").fetchone()[0] >= 1


def test_every_page_has_a_chunk(db):
    for d in db.execute("SELECT doc_id, pages FROM documents"):
        have = set()
        for r in db.execute("SELECT page_start, page_end FROM chunks WHERE doc_id=?", (d["doc_id"],)):
            have.update(range(r["page_start"], r["page_end"] + 1))
        assert have == set(range(1, d["pages"] + 1))


def test_extract_headings_levels(sample_pdf_dir):
    doc = extract_pdf(sample_pdf_dir / "01_pump_guide.pdf")
    heads = [(b.level, b.number, b.text) for b in doc.blocks if b.kind == "heading"]
    assert (1, "1", "概要") in heads and (2, "2.1", "F-101 吸込み圧低下") in heads
    assert doc.n_pages == 3 and doc.title.startswith("ひまわりポンプ")


# ---- PDF なしの単体テスト
def P(text, page=1):
    return Block("para", text, page)


def test_split_blocks_never_cuts_table():
    table = Block("table", "| a | b |\n|---|---|\n" + "\n".join(f"| {i} | x |" for i in range(200)), 1)
    parts = split_blocks([P("前の文章。" * 10), table, P("後の文章。" * 10)], 300)
    holders = [p for p in parts if any(b.kind == "table" for b in p)]
    assert len(holders) == 1 and table in holders[0]           # 上限を超えても表は1つの塊に残る


def test_split_blocks_short_section_is_single_chunk():
    assert len(split_blocks([P("短い。"), P("これも短い。")], 800)) == 1


def test_oversize_single_paragraph_is_split_by_sentences():
    parts = split_blocks([P("これは文です。" * 100)], 200)
    assert len(parts) > 1
    assert all(len(b.text) <= 200 + len(OVERLAP_PREFIX) + 10 for p in parts for b in p)


def test_build_chunks_drops_cover_and_keeps_heading_path(domain):
    doc = ExtractedDoc("x_guide.pdf", "題名", "0", 1, "")
    doc.blocks = [Block("heading", "題名", 1, 1), P("DOC-ZZ-001 Rev.1.0"), Block("heading", "概要", 1, 1, "1"),
                  Block("heading", "詳細", 1, 2, "1.1"), P("本文です。F-101 が出ます。")]
    cs = build_chunks(doc, domain, "x", None, None)
    assert len(cs) == 1 and cs[0].section_path == "題名 > 1. 概要 > 1.1 詳細"
    assert cs[0].codes[0] == {"code": "F-101", "kind": "error"}


def test_notice_code_carries_over_to_following_sections(domain):
    # 速報番号が章の見出しにあり、小見出し・後続の節には無い場合も、同じ速報の節として primary_code を引き継ぐ
    doc = ExtractedDoc("x_ops.pdf", "題名", "0", 1, "")
    doc.blocks = [Block("heading", "速報 NT-2026-009", 1, 1), Block("heading", "F-101 の再発防止", 1, 2),
                  P("発行日: 2026-01-01"),
                  Block("heading", "対象", 1, 1, "1"), Block("table", "| 項目 | 条件 |\n|---|---|\n| 機種 | F-1 |", 1),
                  Block("heading", "次の話", 1, 1, "2"), P("別の本文です。")]
    cs = build_chunks(doc, domain, "x", None, None)
    assert [c.primary_code for c in cs] == ["NT-2026-009"] * 3


def test_notice_title_is_in_path_of_following_sections(domain):
    # 速報の「対象」などの節の道すじと検索文字列に、速報番号と題名が入る（節の本文だけでは何の速報か分からないため）
    doc = ExtractedDoc("x_ops.pdf", "題名", "0", 1, "")
    doc.blocks = [Block("heading", "速報 NT-2026-009", 1, 1), Block("heading", "F-101 の再発防止", 1, 2),
                  P("発行日: 2026-01-01"),
                  Block("heading", "対象", 1, 1, "1"), P("機種 F-1 のみ。"),
                  Block("heading", "別の資料", 1, 1, "2"), P("別の本文です。")]
    cs = build_chunks(doc, domain, "x", None, None)
    assert "NT-2026-009" in cs[1].section_path and "F-101 の再発防止" in cs[1].search_text
    assert cs[0].section_path.count("F-101 の再発防止") == 1


def test_chunks_jsonl_written(tmp_path, sample_pdf_dir, domain):
    out = tmp_path / "c.jsonl"
    from ragkit.store import ingest
    ingest(str(sample_pdf_dir), domain, str(tmp_path / "r.db"), chunks_out=str(out))
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert rows and {"chunk_id", "section_path", "page_start", "codes"} <= set(rows[0])
