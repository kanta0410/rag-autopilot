"""エージェントのループ上限・道具・通常 RAG→エージェントの切替・API キーを子に渡さないこと。"""
import json
import os

import pytest

from ragkit import agent as agent_mod
from ragkit.agent import MAX_STEPS, merge_evidence, run_agent
from ragkit.llm import clean_env, extractive_llm
from ragkit.rag import Engine
from ragkit.tools import TOOL_NAMES, Toolbox

SEED = [{"chunk_id": "x-p1-000", "doc_name": "D", "page_start": 1, "page_end": 1, "body": "本文", "body_head": "本文"}]


# ---- 道具4つ
def test_four_tools(db, domain):
    assert TOOL_NAMES == ("search", "lookup_code", "get_chunk", "check_applicability")
    tb = Toolbox(db, domain)
    s = tb.run("search", {"query": "F-205 モーター過熱", "k": 3})
    assert s["hits"] and len(s["hits"]) <= 3
    lc = tb.run("lookup_code", {"code": "F-101"})
    assert lc["n"] >= 1 and all("F-101" in h["body"] or "F-101" in (h["heading"] or "") for h in lc["hits"])
    cid = s["hits"][0]["chunk_id"]
    assert tb.run("get_chunk", {"chunk_id": cid})["chunk_id"] == cid
    assert "error" in tb.run("get_chunk", {"chunk_id": "nope"})
    chk = tb.run("check_applicability", {"model": "HP-200", "lot": "L2403", "fw": "2.1.0"})
    assert chk["checks"][0]["verdict"] == "対象"
    assert "error" in tb.run("no_such_tool", {})


# ---- ループ
def test_loop_stops_at_max_steps_even_if_llm_never_stops(db, domain, fake_llm, monkeypatch):
    monkeypatch.setattr(agent_mod, "evidence_sufficient", lambda *a, **k: {"sufficient": False, "missing": "もっと"})
    llm = fake_llm(agent_forever=True)
    ag = run_agent(domain, Toolbox(db, domain), "質問", SEED, "", llm)
    assert ag["tool_calls"] == MAX_STEPS == 5
    assert llm.calls.count("agent") == MAX_STEPS


def test_loop_stops_when_llm_says_done(db, domain, fake_llm, monkeypatch):
    monkeypatch.setattr(agent_mod, "evidence_sufficient", lambda *a, **k: {"sufficient": False, "missing": "x"})
    ag = run_agent(domain, Toolbox(db, domain), "質問", SEED, "", fake_llm(agent_script=[{"done": True}]))
    assert ag["tool_calls"] == 0


def test_loop_stops_when_sufficient_and_records_first_hit_step(db, domain, fake_llm, monkeypatch):
    calls = {"n": 0}

    def suff(*a, **k):
        calls["n"] += 1
        return {"sufficient": calls["n"] >= 3}   # 1手目の道具のあとで足りる
    monkeypatch.setattr(agent_mod, "evidence_sufficient", suff)
    llm = fake_llm(agent_script=[{"tool": "lookup_code", "args": {"code": "F-205"}}])
    ag = run_agent(domain, Toolbox(db, domain), "F-205 は？", SEED, "", llm)
    assert ag["tool_calls"] == 1
    new_ids = [c for c, s in ag["first_hit_at"].items() if s == 1]
    assert new_ids and ag["first_hit_at"]["x-p1-000"] == 0


def test_bad_llm_output_stops_loop(db, domain, monkeypatch):
    monkeypatch.setattr(agent_mod, "evidence_sufficient", lambda *a, **k: {"sufficient": False, "missing": "x"})
    ag = run_agent(domain, Toolbox(db, domain), "q", SEED, "", lambda s, p: {"ok": True, "text": "json じゃない"})
    assert ag["tool_calls"] == 0
    ag = run_agent(domain, Toolbox(db, domain), "q", SEED, "", lambda s, p: {"ok": False, "error": "boom"})
    assert ag["trace"][-1]["type"] == "llm_error"


def test_merge_evidence_dedups():
    memo = []
    added = merge_evidence(memo, {"hits": [{"chunk_id": "a"}, {"chunk_id": "a"}, {"chunk_id": "b"}]}, 1)
    assert [e["chunk_id"] for e in added] == ["a", "b"] and len(memo) == 2
    assert merge_evidence(memo, {"hits": [{"chunk_id": "a"}]}, 2) == []


# ---- 通常 RAG → エージェントの切替
def test_adaptive_uses_normal_rag_when_sufficient(db, domain, fake_llm):
    llm = fake_llm()
    r = Engine(db, domain, llm).answer("F-101 が出たら最初に何を確認する？")
    assert r["agent_used"] is False and r["refused"] is False and r["tool_calls"] == 1
    assert "agent" not in llm.calls and r["citations"][0]["chunk_id"] in r["evidence_chunk_ids"]


def test_adaptive_switches_to_agent_when_insufficient(db, domain, fake_llm):
    # 複合質問（要素2つ）で、下書きの答えは1文 → ルールで「足りない」→ エージェント
    llm = fake_llm(agent_script=[{"tool": "lookup_code", "args": {"code": "F-205"}}, {"done": True}])
    r = Engine(db, domain, llm).answer("F-101 の原因は？ また F-205 が3回出たらどうする？")
    assert r["agent_used"] is True and r["tool_calls"] >= 1
    assert any(t.get("phase") == "sufficiency" and not t["sufficient"] for t in r["trace"])
    assert llm.calls.count("agent") >= 1


def test_normal_mode_never_uses_agent_and_agent_mode_always_does(db, domain, fake_llm):
    llm = fake_llm()
    q = "F-101 の原因は？ また F-205 が3回出たらどうする？"
    assert Engine(db, domain, llm).answer(q, "normal")["agent_used"] is False
    llm2 = fake_llm(agent_script=[{"done": True}])
    assert Engine(db, domain, llm2).answer("F-101 は？", "agent")["agent_used"] is True


def test_pre_gate_stops_before_llm(db, domain, fake_llm):
    llm = fake_llm()
    r = Engine(db, domain, llm).answer("F-999 が出た")
    assert r["refused"] and r["pre_gate"] and llm.calls == []


def test_post_gate_blocks_fabricated_citation(db, domain, fake_llm):
    r = Engine(db, domain, fake_llm(answer_mode="bad_cite")).answer("F-101 が出たら最初に何を確認する？", "normal")
    assert r["refused"] is True and r["post_gate"][0].startswith("G5")


def test_post_gate_blocks_broken_json(db, domain, fake_llm):
    r = Engine(db, domain, fake_llm(answer_mode="bad_json")).answer("F-101 が出たら？", "normal")
    assert r["refused"] is True and r["post_gate"][0].startswith("G4")


def test_no_llm_does_not_crash_and_refuses(db, domain):
    r = Engine(db, domain, None).answer("F-101 が出たら？", "adaptive")
    assert r["answer"] in (domain.refusal_text, None)


def test_extractive_llm_wires_end_to_end(db, domain):
    r = Engine(db, domain, extractive_llm).answer("F-205 は何度で出る？", "normal")
    assert r["refused"] is False and r["citations"]


# ---- 秘密
def test_api_keys_are_stripped_for_child_processes(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("SOME_OTHER_api_key", "y")
    monkeypatch.setenv("KEEP_ME", "1")
    env = clean_env()
    assert not any(k.upper().endswith("_API_KEY") for k in env) and env["KEEP_ME"] == "1"
    assert "PATH" in env or "Path" in env


def test_tests_never_call_real_claude(monkeypatch):
    import ragkit.llm as L
    monkeypatch.setattr(L.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("claude を呼んだ")))
    assert os.environ["RAGKIT_EMBEDDER"] == "hash"
    L.extractive_llm("あなたは", "x")   # 偽の LLM は subprocess を使わない


def test_cli_ask_without_llm_shows_search_and_gate(db_path, capsys):
    from ragkit.cli import main
    assert main(["--db", db_path, "ask", "F-999 が出た", "--llm", "none"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["pre_gate_stop"] is True and out["pre_gate"][0].startswith("G1")
    assert main(["--db", db_path, "ask", "赤ランプが出た", "--llm", "none"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["pre_gate_stop"] is False and out["hits"] and out["query_info"]["via_alias"] == ["赤ランプ→F-101"]
