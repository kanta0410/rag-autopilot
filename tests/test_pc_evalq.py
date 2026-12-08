"""pc-ask と評価(設計 4章・5章)。偽の LLM と tmp_path だけ。"""
from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import pytest
import yaml
from pc_ast_rules import check_pc_package, check_source, PC_DIR

from autopilot.pc import ask_pc, evalq
from autopilot.pc.kbwrite import write_card, write_ingest_copy
from autopilot.pc.sink import Sink

CORE = "芯の文: この人は名古屋で働く営業担当で、見積の単価を大事にする。"
N_CARDS = 12


def make_cards(n=N_CARDS):
    cards = []
    for i in range(1, n + 1):
        cards.append({
            "id": f"c-{i:04d}", "title": f"話題{i}の見積", "source": f"docs/資料{i}.docx",
            "source_kind": "docx", "source_mtime": "2026-04-12", "topic": ["仕事"], "kind": "fact",
            "by_me": "yes", "confidence": "high", "created": "2026-12-12",
            "points": [f"話題{i}の単価は {i * 1000} 円", f"話題{i}の期限は {i} 月末"],
            "about_me": ["見積を作る"], "quotes": [f"単価は {i * 1000} 円とする。"],
        })
    return cards


class FakePool:
    """as_llm("answerer") は先頭の資料を引用する。call_json は問いと採点を返す。"""

    def __init__(self, answer_mode="cite_first", judge_ok=True):
        self.answer_mode, self.judge_ok = answer_mode, judge_ok
        self.answer_calls: list[dict] = []
        self.json_calls: list[dict] = []

    def as_llm(self, role):
        def llm(system, prompt):
            self.answer_calls.append({"role": role, "system": system, "prompt": prompt})
            m = re.search(r"【資料1】chunk_id: (\S+) ／ 文書: (.+?)(?: ／ 文書番号:[^／]*)? ／ p\.(\d+)", prompt)
            if self.answer_mode == "refuse" or not m:
                body = {"answer": "KB からは分かりません。", "citations": [], "refused": True}
            else:
                cid, doc, page = m.group(1), m.group(2), int(m.group(3))
                body = {"answer": f"答えです【{doc} p.{page}】",
                        "citations": [{"doc": doc, "page": page, "chunk_id": cid}], "refused": False}
            return {"ok": True, "text": json.dumps(body, ensure_ascii=False)}
        return llm

    def call_json(self, role, system, prompt, required):
        self.json_calls.append({"role": role, "system": system, "prompt": prompt})
        if "questions" in required:
            ids = re.findall(r'"card_id": "(c-\d+)"', prompt)
            m = re.search(r"fact: (\d+) 問・refuse: (\d+) 問", prompt)
            nf, nr = int(m.group(1)), int(m.group(2))
            qs = [{"q": f"{cid} の単価は?", "card_id": cid, "kind": "fact", "expected": "単価"} for cid in ids[:nf]]
            qs.append({"q": "存在しないカードの問い", "card_id": "c-9999", "kind": "fact", "expected": "x"})
            qs += [{"q": f"火星の天気は{i}?", "card_id": "", "kind": "refuse", "expected": ""} for i in range(nr)]
            return {"questions": qs}
        return {"ok": self.judge_ok, "reason": "テスト"}


@pytest.fixture()
def env(tmp_path):
    work, kb = tmp_path / "work", tmp_path / "kb"
    sink = Sink(kb, work)
    cards = make_cards()
    for i, c in enumerate(cards, 1):
        write_card(sink, kb, c, i)
        write_ingest_copy(sink, work, c, i)
    return tmp_path, sink, work, kb, cards


def test_prepare_ask_one_card_one_chunk(env):
    _, sink, work, kb, cards = env
    db = ask_pc.prepare_ask(sink, work, kb, CORE, cards)
    assert db == work / "data" / "rag.db" and db.exists()
    con = sqlite3.connect(str(db))
    try:
        n = con.execute("select count(*) from chunks").fetchone()[0]
        docs = con.execute("select count(*) from documents").fetchone()[0]
    finally:
        con.close()
    assert n == N_CARDS == docs
    cm = json.loads((work / "cardmap.json").read_text(encoding="utf-8"))
    assert cm["c-0001.md"]["source"] == "docs/資料1.docx" and cm["c-0001.md"]["id"] == "c-0001"


def test_domain_yaml_has_core(env):
    _, sink, work, kb, cards = env
    ask_pc.prepare_ask(sink, work, kb, CORE, cards)
    d = yaml.safe_load((work / "domain" / "domain.yaml").read_text(encoding="utf-8"))
    assert d["name"] == "my-kb" and d["refusal_text"] == "KB からは分かりません。"
    assert d["cos_threshold"] == 0.0 and d["max_chunk_chars"] == 2000
    assert CORE in d["system_prompt_extra"]


def test_ask_passes_core_and_cards(env):
    _, sink, work, kb, cards = env
    ask_pc.prepare_ask(sink, work, kb, CORE, cards)
    pool = FakePool()
    res = ask_pc.ask(work, "話題3の単価は?", pool)
    assert CORE in pool.answer_calls[0]["system"]
    assert pool.answer_calls[0]["role"] == "answerer"
    assert not res.get("refused")
    assert res["cards"], res
    c = res["cards"][0]
    assert re.fullmatch(r"c-\d{4}", c["id"]) and c["source"].startswith("docs/資料")


def test_print_answer(capsys):
    ask_pc.print_answer({"answer": "こたえ", "refused": False, "cards": [{"id": "c-0001", "source": "docs/a.docx"}]})
    out = capsys.readouterr().out
    assert "こたえ" in out and "c-0001" in out and "docs/a.docx" in out
    ask_pc.print_answer({"answer": "", "refused": True, "cards": []})
    assert "KB に無いので断りました" in capsys.readouterr().out


def test_main_without_db_returns_2(tmp_path, capsys):
    rc = ask_pc.main(tmp_path / "work", ["質問"], FakePool())
    assert rc == 2
    assert "pc-build" in capsys.readouterr().err


def test_main_asks(env, capsys):
    _, sink, work, kb, cards = env
    ask_pc.prepare_ask(sink, work, kb, CORE, cards)
    assert ask_pc.main(work, ["話題2の", "単価は?"], FakePool()) == 0
    assert "c-" in capsys.readouterr().out


def test_make_questions(env):
    _, _, _, _, cards = env
    pool = FakePool()
    qs = evalq.make_questions(pool, cards, 10, seed=1)
    kinds = [q["kind"] for q in qs]
    assert kinds.count("refuse") == 2 and kinds.count("fact") == 8
    ids = {c["id"] for c in cards}
    assert all(q["card_id"] in ids for q in qs if q["kind"] == "fact")
    assert len(pool.json_calls) == 1 and pool.json_calls[0]["role"] == "pc_eval"
    assert qs == evalq.make_questions(FakePool(), cards, 10, seed=1)  # seed で決まる


def test_add_user_questions():
    qs = evalq.add_user_questions([{"q": "a", "card_id": "", "kind": "refuse"}], ["自分の問い1", "自分の問い2"])
    assert [q["kind"] for q in qs] == ["refuse", "user", "user"]


def test_run_eval_and_report(env):
    _, sink, work, kb, cards = env
    ask_pc.prepare_ask(sink, work, kb, CORE, cards)
    pool = FakePool()
    qs = evalq.make_questions(pool, cards, 10, seed=0)
    qs = evalq.add_user_questions(qs, ["自分の問い"])

    def answer_fn(q):
        return ask_pc.ask(work, q, pool)

    # 先頭の資料が必ず当たるとは限らない。出典を偽の答えに差し替えて、率の計算を確かめる
    def perfect(q):
        r = {"answer": "x", "refused": False, "cards": []}
        for it in qs:
            if it["q"] == q:
                if it["kind"] == "fact":
                    r["cards"] = [{"id": it["card_id"], "source": "s"}]
                else:
                    r["refused"] = True
        return r

    res = evalq.run_eval(qs, perfect, FakePool(judge_ok=True))
    assert res["n"] == 10 and res["hit_rate"] == 1.0 and res["cite_rate"] == 1.0 and res["refuse_rate"] == 1.0
    assert res["pass"] is True and len(res["rows"]) == 11

    bad = evalq.run_eval(qs, lambda q: {"answer": "x", "refused": False, "cards": []}, FakePool(judge_ok=True))
    assert bad["refuse_rate"] == 0.0 and bad["cite_rate"] == 0.0 and bad["pass"] is False

    half = evalq.run_eval(qs, lambda q: {"answer": "x", "refused": True, "cards": []}, FakePool())
    assert half["refuse_rate"] == 1.0 and half["hit_rate"] == pytest.approx(0.2)

    nojudge = evalq.run_eval(qs, perfect, FakePool(judge_ok=False))
    assert nojudge["cite_rate"] == 1.0 and nojudge["hit_rate"] < 0.8

    real = evalq.run_eval(qs, answer_fn, pool)  # 実際の ask を通す(率は問わず、動くこと)
    assert 0.0 <= real["hit_rate"] <= 1.0

    evalq.write_report(sink, kb, qs, res)
    rep = (kb / "eval" / "REPORT.md").read_text(encoding="utf-8")
    assert "100%" in rep and "合格" in rep and "○" in rep
    lines = (kb / "eval" / "questions.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 11 and json.loads(lines[0])["q"]


def test_writes_stay_inside_roots(env):
    tmp, sink, work, kb, cards = env
    ask_pc.prepare_ask(sink, work, kb, CORE, cards)
    qs = evalq.make_questions(FakePool(), cards, 10)
    res = evalq.run_eval(qs, lambda q: {"answer": "", "refused": True, "cards": []}, FakePool())
    evalq.write_report(sink, kb, qs, res)
    tops = {p.name for p in tmp.iterdir()}
    assert tops == {"work", "kb"}


def test_ast_rules_clean():
    hits = [h for h in check_pc_package() if h.startswith(("evalq.py", "ask_pc.py"))]
    assert hits == [], hits
    for name in ("evalq.py", "ask_pc.py"):
        assert (PC_DIR / name).exists()
        assert check_source((PC_DIR / name).read_text(encoding="utf-8"), name) == []
