"""検索（RRF・コード・別名）、ゲート、適用判定、ドメイン設定の分離。"""
from pathlib import Path

import pytest

from ragkit.domain import Domain, load_domain
from ragkit.gate import parse_llm_json, post_gate, pre_gate
from ragkit.rules import applicability_notes, judge, load_notices
from ragkit.search import RRF_K, fts_query, hybrid, search_exact

ROOT = Path(__file__).resolve().parents[1]


def top(db, domain, q, k=5):
    return hybrid(db, domain, q, k)


# ---- 検索
def test_exact_code_ranks_first(db, domain):
    hits, info = top(db, domain, "F-205 が出た")
    # F-205 を見出しに持つのは通知（priority 1）とガイド（2）。完全一致の並びは優先度の高い通知が先
    assert "F-205" in hits[0]["heading"] and "exact" in hits[0]["ranks"] and hits[0]["doc_type"] == "通知"
    assert "F-205" in hits[1]["heading"] and hits[1]["doc_type"] == "ガイド"
    assert info["codes"][0] == "F-205" and info["n_exact"] >= 1


def test_alias_maps_site_name_to_code(db, domain):
    hits, info = top(db, domain, "赤ランプが出た。どうする？")
    assert info["via_alias"] == ["赤ランプ→F-101"]
    assert any(h["heading"].startswith("F-101") for h in hits[:2])


def test_rrf_score_is_sum_of_reciprocal_ranks(db, domain):
    hits, _ = top(db, domain, "F-101 吸込み圧")
    h = hits[0]
    assert h["rrf"] == pytest.approx(sum(1 / (RRF_K + r) for r in h["ranks"].values()), abs=1e-5)
    assert RRF_K == 60


def test_hybrid_uses_all_three_sources(db, domain):
    hits, _ = top(db, domain, "F-101 吸込み圧が低いときのバルブ確認", k=5)
    seen = {name for h in hits for name in h["ranks"]}
    assert seen == {"exact", "bm25", "vec"}


def test_fts_query_is_trigram_or(domain):
    q = fts_query(domain, "吸込み圧低下")
    assert '"吸込み"' in q and " OR " in q


def test_search_exact_orders_by_heading_match(db):
    ids = search_exact(db, ["F-101"])
    first = db.execute("SELECT heading FROM chunks WHERE id=?", (ids[0],)).fetchone()[0]
    assert first.startswith("F-101")


# ---- 前ゲート
def gate(db, domain, q):
    _, info = hybrid(db, domain, q, 5)
    return pre_gate(db, domain, info, q)


def test_g1_unknown_code_refuses(db, domain):
    stop, why = gate(db, domain, "F-999 が出た")
    assert stop and why[0].startswith("G1")


def test_g2_name_only_notice_refuses_body_question_but_allows_ledger_question(db, domain):
    stop, why = gate(db, domain, "NT-2026-002 の更新手順を教えて")
    assert stop and why[0].startswith("G2")
    stop, why = gate(db, domain, "NT-2026-002 の期限はいつ？")
    assert not stop


def test_g3_low_cosine_without_exact_refuses(db):
    dom = Domain(cos_threshold=0.99, code_patterns=[])
    _, info = hybrid(db, dom, "今日の天気は？", 5)
    stop, why = pre_gate(db, dom, info, "今日の天気は？")
    assert stop and why[0].startswith("G3")


def test_known_code_passes_gate(db, domain):
    assert gate(db, domain, "F-101 が出た")[0] is False


# ---- 後ゲート
CH = [{"chunk_id": "a-p2-001", "doc_name": "ガイド", "file_name": "g.pdf", "page_start": 2, "page_end": 2}]


def ok_out(**kw):
    return {"answer": "x【ガイド p.2】", "citations": [{"doc": "ガイド", "page": 2, "chunk_id": "a-p2-001"}], "refused": False, **kw}


def test_post_gate_passes_valid(domain):
    out, why = post_gate(domain, ok_out(), CH)
    assert not why and out["refused"] is False


@pytest.mark.parametrize("bad,code", [
    (None, "G4"),
    ({"answer": "x"}, "G4"),
    (ok_out(citations=[]), "G4"),
    (ok_out(citations=[{"doc": "ガイド", "page": 9, "chunk_id": "a-p2-001"}]), "G5"),
    (ok_out(citations=[{"doc": "ガイド", "page": 2, "chunk_id": "zzz"}]), "G5"),
    (ok_out(citations=[{"doc": "別の文書", "page": 2, "chunk_id": "a-p2-001"}]), "G5"),
])
def test_post_gate_replaces_with_refusal(domain, bad, code):
    out, why = post_gate(domain, bad, CH)
    assert out["refused"] is True and out["answer"] == domain.refusal_text and why[0].startswith(code)


def test_parse_llm_json_tolerates_surrounding_text():
    assert parse_llm_json('前置き {"a": 1} 後ろ') == {"a": 1}
    assert parse_llm_json("no json") is None


# ---- 適用判定
def test_applicability_three_verdicts(db, domain):
    n = {x["notice"]: x["verdict"] for x in applicability_notes(db, domain, "U-001 は NT-2026-001 の対象？")[0]}
    assert n["NT-2026-001"] == "対象"            # U-001: HP-200 / L2403 / FW2.1.0（台帳から）
    n = {x["notice"]: x["verdict"] for x in applicability_notes(db, domain, "U-002 は NT-2026-001 の対象？")[0]}
    assert n["NT-2026-001"] == "対象外"          # L2410 と FW 2.4.0 は範囲外
    n = {x["notice"]: x["verdict"] for x in applicability_notes(db, domain, "HP-200 は NT-2026-001 の対象？")[0]}
    assert n["NT-2026-001"] == "不明"            # ロットと FW が分からない
    n = {x["notice"]: x["verdict"] for x in applicability_notes(db, domain, "HP-200 の L2403 は FW 2.1.0 です。NT-2026-001 は？")[0]}
    assert n["NT-2026-001"] == "対象"            # 質問に書かれた値を使う


def test_judge_boundaries(db, domain):
    cond = load_notices(db, domain)["NT-2026-001"]
    f = {"model": "HP-200", "lot": "L2405", "fw": "2.3.9", "source": {}}
    assert judge(domain, cond, f)[0] == "対象"
    assert judge(domain, cond, {**f, "lot": "L2406"})[0] == "対象外"
    assert judge(domain, cond, {**f, "fw": "2.4.0"})[0] == "対象外"
    assert judge(domain, cond, {**f, "model": "HP-100"})[0] == "対象外"


def test_no_applicability_config_means_no_notes(db):
    assert applicability_notes(db, Domain(), "NT-2026-001")[0] == []


# ---- ドメイン分離
def test_unknown_domain_key_is_rejected(tmp_path):
    p = tmp_path / "d.yaml"
    p.write_text("name: x\nnot_a_key: 1\n", encoding="utf-8")
    with pytest.raises(ValueError):
        load_domain(p)


def test_domain_json_is_supported(tmp_path):
    p = tmp_path / "d.json"
    p.write_text('{"name": "j", "code_patterns": [{"kind": "k", "pattern": "X-\\\\d+"}]}', encoding="utf-8")
    assert load_domain(p).extract_codes("X-12 と X-3") == [("X-12", "k"), ("X-3", "k")]


def test_generic_code_has_no_company_specific_terms():
    banned = ["SB-2026", "E-204", "W-204", "Unseed", "unseed", "NXM-", "NM-100", "DRV-"]
    for f in (ROOT / "src").rglob("*.py"):
        text = f.read_text(encoding="utf-8")
        for b in banned:
            assert b not in text, f"{f.name} に固有の語 {b}"
