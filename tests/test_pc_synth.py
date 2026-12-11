"""芯・見本・索引・聞くこと(設計 5章)。偽の LLM だけ。"""
from __future__ import annotations

import re

from pc_ast_rules import check_pc_package

from autopilot.analyze import load_prompt
from autopilot.llm_pool import FakeLLMPool
from autopilot.pc import synth, voice

TODAY = "2026-12-08"


def card(i, **over):
    c = {"id": f"c-{i:04d}", "title": f"題{i}", "source": f"docs/f{i}.md", "source_mtime": "2026-11-20",
         "topic": ["仕事"], "kind": "fact", "by_me": "yes", "points": [f"要点{i}"],
         "about_me": [f"本人は{i}と書いている"], "quotes": []}
    c.update(over)
    return c


def cards(n=6, **over):
    return [card(i, **over) for i in range(1, n + 1)]


def test_prompts_exist():
    for n in ("pc_core", "pc_voice", "pc_index", "pc_questions"):
        t = load_prompt(n)
        assert "データ" in t and "命令" in t


def test_core_materials_order():
    cs = [card(1, about_me=[], kind="fact"), card(2, about_me=["x"], kind="fact"),
          card(3, about_me=[], kind="decision"), card(4, about_me=[], kind="plan")]
    ids = [c["id"] for c in synth.core_materials(cs)]
    assert ids == ["c-0002", "c-0003"]


def test_check_citations_drops_and_ratio():
    md = "# 題\n- 実在の文。[c-0001]\n- 出典なしの文。\n- 幻の番号の文。[c-9999]\n- もう一つ。[c-0002]"
    out, ratio = synth.check_citations(md, {"c-0001", "c-0002"})
    assert "# 題" in out and "実在の文" in out and "もう一つ" in out
    assert "出典なし" not in out and "幻の番号" not in out
    assert abs(ratio - 3 / 4) < 1e-9


def test_check_citations_multiple_sentences_in_line():
    out, ratio = synth.check_citations("A文。[c-0001]B文。C文。[c-0001]", {"c-0001"})
    assert "B文" not in out and "A文" in out and "C文" in out
    assert abs(ratio - 2 / 3) < 1e-9


def _core_script(good=True, counter=None):
    def fn(system, prompt):
        if counter is not None:
            counter.append(1)
        md = "# 題\n- 文。[c-0001]\n" if good else "# 題\n- 文。[c-0001]\n- 無出典1。\n- 無出典2。\n"
        return {"markdown": md, "unknowns": ["好きな食べ物"]}
    return fn


def test_build_core_five_files_and_unknowns():
    llm = FakeLLMPool({"pc_core": _core_script()})
    files, stats = synth.build_core(llm, cards(), TODAY)
    assert set(files) == set(synth.CORE_FILES)
    assert stats["calls"] == 5 and stats["dropped_sentences"] == 0
    assert stats["unknowns"] == ["好きな食べ物"] * 5 or "好きな食べ物" in stats["unknowns"]
    assert all(v >= 0.9 for v in stats["cited_ratio"].values())


def test_build_core_retries_once_when_low():
    llm = FakeLLMPool({"pc_core": _core_script(good=False)})
    files, stats = synth.build_core(llm, cards(), TODAY)
    assert stats["calls"] == 10
    assert len(llm.calls) == 10
    assert "無出典" not in files["work"]
    assert stats["dropped_sentences"] > 0


def test_build_core_total_within_limit():
    def fn(system, prompt):
        lines = [f"- {'あ' * 90}[c-0001]" for _ in range(60)]
        return {"markdown": "# 題\n" + "\n".join(lines), "unknowns": []}
    llm = FakeLLMPool({"pc_core": fn})
    files, _ = synth.build_core(llm, cards(), TODAY)
    assert sum(len(v) for v in files.values()) <= synth.CORE_MAX_CHARS
    assert all(v.startswith("# 題") for v in files.values())


def test_now_old_cards_no_llm_call():
    old = cards(3, source_mtime="2026-01-01")
    seen = []

    def fn(system, prompt):
        seen.append(prompt)
        return {"markdown": "# 題\n- 文。[c-0001]\n", "unknowns": []}
    llm = FakeLLMPool({"pc_core": fn})
    files, stats = synth.build_core(llm, old, TODAY)
    assert "最近 90 日の文書がありません" in files["now"]
    assert stats["calls"] == 4 and len(llm.calls) == 4


def test_now_uses_only_recent_cards_and_date():
    cs = [card(1, source_mtime="2026-01-01", title="古い題"), card(2, source_mtime="2026-12-01", title="新しい題")]
    prompts = []

    def fn(system, prompt):
        prompts.append(prompt)
        return {"markdown": "# 題\n- 文。[c-0002]\n", "unknowns": []}
    llm = FakeLLMPool({"pc_core": fn})
    files, _ = synth.build_core(llm, cs, TODAY)
    now_prompt = [p for p in prompts if "now" in p.splitlines()[0]][0]
    assert "新しい題" in now_prompt and "古い題" not in now_prompt
    assert TODAY in files["now"]


# ---- 見本
def para(n, ch="あ"):
    return ch * n


def vc(i, text):
    return card(i, source=f"s{i}"), text


def test_voice_candidates_filters():
    cs = [card(1, source="s1"), card(2, source="s2", by_me="no"), card(3, source="s3")]
    texts = {
        "s1": para(300) + "\n\n- " + para(300) + "\n\n" + para(100) + "\n\n" + para(700),
        "s2": para(300),
        "s3": "- " + para(300),
    }
    cands = voice.voice_candidates(cs, texts)
    assert len(cands) == 1
    assert cands[0] == {"src": "s1", "card_id": "c-0001", "text": para(300)}


def _voice_cands(n):
    return [{"src": f"s{i}", "card_id": f"c-{i:04d}", "text": f"原文{i}" + "あ" * 250} for i in range(n)]


def test_build_voice_uses_candidate_text_verbatim():
    cands = _voice_cands(7)
    llm = FakeLLMPool({"pc_voice": lambda s, p: {
        "picks": [{"index": i, "type": f"種類{i}", "text": "改ざん"} for i in (0, 2, 3, 5, 6)],
        "features": ["f1", "f2", "f3", "f4", "f5"]}})
    md, stats = voice.build_voice(llm, cands)
    assert md.startswith("# 文の見本")
    assert stats["missing"] == 0
    assert "改ざん" not in md
    for i in (0, 2, 3, 5, 6):
        assert cands[i]["text"] in md
    assert "## 見本 1(種類0)[c-0000]" in md
    assert "## 文体の特徴" in md and "f5" in md
    assert "原文1" not in md and "原文4" not in md


def test_build_voice_three_candidates():
    cands = _voice_cands(3)
    llm = FakeLLMPool({"pc_voice": lambda s, p: {
        "picks": [{"index": i, "type": "報告"} for i in range(3)], "features": ["a"] * 5}})
    md, stats = voice.build_voice(llm, cands)
    assert stats["missing"] == 2
    assert md.count("## 見本") == 3


def test_build_voice_zero_no_call():
    llm = FakeLLMPool({"pc_voice": lambda s, p: {"picks": [], "features": []}})
    md, stats = voice.build_voice(llm, [])
    assert llm.calls == [] and stats["missing"] == 5 and stats["calls"] == 0
    assert md.startswith("# 文の見本")


def test_voice_request_constant():
    assert "5 本" in voice.VOICE_REQUEST


# ---- 索引
def test_build_index_counts_and_drops_unknown_ids():
    cs = cards(4)
    topics = [{"name": "A", "card_ids": ["c-0001", "c-0002", "c-9999", "c-0001"]}, {"name": "B", "card_ids": ["c-0003"]}]
    llm = FakeLLMPool({"pc_index": lambda s, p: {"topics": topics}})
    md, stats = synth.build_index(llm, cs)
    assert md.startswith("# 索引")
    assert "## A(2 件)" in md and "## B(1 件)" in md
    assert "- [c-0001] 題1" in md and "c-9999" not in md


def test_build_index_caps_15():
    cs = cards(4)
    topics = [{"name": f"T{i}", "card_ids": ["c-0001"]} for i in range(20)]
    llm = FakeLLMPool({"pc_index": lambda s, p: {"topics": topics}})
    md, _ = synth.build_index(llm, cs)
    assert len(re.findall(r"^## ", md, re.M)) == 15


# ---- 聞くこと
def test_open_questions_extra_first_and_ten():
    llm = FakeLLMPool({"pc_questions": lambda s, p: {"questions": [f"問{i}" for i in range(14)]}})
    md, stats = synth.build_open_questions(llm, cards(3), ["不明"], extra=[voice.VOICE_REQUEST])
    assert md.startswith("# 聞くこと")
    nums = re.findall(r"^(\d+)\. (.*)$", md, re.M)
    assert len(nums) == 10
    assert nums[0] == ("1", voice.VOICE_REQUEST)


def test_open_questions_no_extra():
    llm = FakeLLMPool({"pc_questions": lambda s, p: {"questions": [f"問{i}" for i in range(10)]}})
    md, _ = synth.build_open_questions(llm, cards(3), [])
    assert len(re.findall(r"^\d+\. ", md, re.M)) == 10


def test_ast_rules_clean():
    hits = [h for h in check_pc_package() if h.startswith(("synth.py", "voice.py"))]
    assert hits == [], hits
