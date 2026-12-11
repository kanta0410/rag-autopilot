"""カード化(設計 5章・作業表 P09)。親が先に書いた合格のテスト。子は変えない。

契約(autopilot.pc.cards):
- batch_items(items, max_items=10, max_chars=30000) -> list[list[dict]]   順を保って束ねる
- make_cards(llm, items, role="pc_card", today="2026-12-12") -> tuple[list[dict], dict]
    items: {"tid", "path", "kind", "mtime", "text", "by_me_hint"}(mtime は "YYYY-MM-DD")
    束ごとに llm.call_json(role, system, prompt, required=["cards"]) を 1 回(壊れた JSON のやり直しは call_json の中)。
    返答: {"cards": [{"src": tid, "title", "topic": [...], "kind", "by_me", "confidence", "points": [...],
                      "about_me": [...], "quotes": [...]} | {"src": tid, "skip": true, "reason": "..."}]}
    返すカード: kbwrite の形(id は付けない。"src" を残す)。source=元のパス・source_kind・source_mtime・created=today。
    知らない src・必須の欄が無い物は捨てる。kind・by_me・confidence の知らない値は既定(fact・unknown・low)に直す。
    by_me_hint が "yes"/"no" なら、それを優先(LLM は unknown のときだけ決める)。
    stats: {"calls", "cards", "skipped", "failed_batches"}
- 指示書は src/autopilot/prompts/pc_card.md(資料の文はプロンプト側。指示書には入れない)
"""
from __future__ import annotations

import json
import re

from autopilot.llm_pool import FakeLLMPool
from autopilot.pc import cards


def _items(n):
    return [{"tid": f"t{i:03d}", "path": f"D:/docs/メモ {i}.md", "kind": "md", "mtime": "2026-04-12",
             "text": f"本文 {i} " + "あ" * 50, "by_me_hint": "unknown"} for i in range(n)]


def _reply_all(system, prompt):
    tids = re.findall(r"\bt\d{3}\b", prompt)
    out = []
    for t in dict.fromkeys(tids):
        out.append({"src": t, "title": f"題 {t}", "topic": ["仕事/営業"], "kind": "decision", "by_me": "yes",
                    "confidence": "mid", "points": ["要点"], "about_me": ["小さく試すと書いてある"],
                    "quotes": ["小さく試す"]})
    return {"cards": out}


def test_25_items_make_3_calls():
    llm = FakeLLMPool({"pc_card": _reply_all})
    got, stats = cards.make_cards(llm, _items(25))
    assert stats["calls"] == 3 and len(llm.calls) == 3
    assert len(got) == 25 and stats["cards"] == 25
    c = got[0]
    assert c["src"] == "t000" and c["source"] == "D:/docs/メモ 0.md" and c["source_kind"] == "md"
    assert c["source_mtime"] == "2026-04-12" and c["created"] == "2026-12-12"
    assert "id" not in c or not c["id"]


def test_batch_respects_char_limit():
    items = _items(5)
    for it in items:
        it["text"] = "あ" * 12000
    batches = cards.batch_items(items, max_items=10, max_chars=30000)
    assert [len(b) for b in batches] == [2, 2, 1]
    assert [i["tid"] for b in batches for i in b] == [i["tid"] for i in items]


def test_broken_json_is_retried_once():
    n = {"k": 0}

    def flaky(system, prompt):
        n["k"] += 1
        return "壊れた返事 {" if n["k"] == 1 else _reply_all(system, prompt)
    llm = FakeLLMPool({"pc_card": flaky})
    got, stats = cards.make_cards(llm, _items(3))
    assert len(llm.calls) == 2 and len(got) == 3


def test_broken_twice_counts_failed_batch():
    llm = FakeLLMPool({"pc_card": lambda s, p: "だめ"})
    got, stats = cards.make_cards(llm, _items(3))
    assert got == [] and stats["failed_batches"] == 1


def test_skip_and_unknown_src_and_bad_values():
    def reply(system, prompt):
        return {"cards": [
            {"src": "t000", "skip": True, "reason": "様式だけ"},
            {"src": "t999", "title": "知らない", "points": ["x"]},
            {"src": "t001", "title": "値が変", "kind": "wow", "by_me": "maybe", "confidence": "??",
             "points": ["x"], "about_me": [], "quotes": []},
            {"src": "t002"},
        ]}
    items = _items(3)
    items[1]["by_me_hint"] = "no"
    got, stats = cards.make_cards(FakeLLMPool({"pc_card": reply}), items)
    assert [c["src"] for c in got] == ["t001"]
    assert got[0]["kind"] == "fact" and got[0]["by_me"] == "no" and got[0]["confidence"] == "low"
    assert stats["skipped"] == 1


def test_prompt_file_exists_and_system_has_no_document_text():
    llm = FakeLLMPool({"pc_card": _reply_all})
    cards.make_cards(llm, _items(2))
    call = llm.calls[0]
    assert "本文 0" in call["prompt"] and "本文 0" not in call["system"]
    from pathlib import Path
    p = Path(cards.__file__).resolve().parents[1] / "prompts" / "pc_card.md"
    assert p.exists() and "JSON" in p.read_text(encoding="utf-8")
    json.dumps(call["prompt"])  # 送る形は文字列
