"""LLM 判定（偽の LLM）・フェーズ別の集計・ダッシュボード。本物の claude は呼ばない。"""
import json

import evaldb
import judge as judge_mod
import phase_dashboard
import phases
import report as report_mod
import run_eval
from ragkit.rag import Engine


def fixed(obj_or_text, calls=None):
    def llm(system, prompt):
        if calls is not None:
            calls.append(prompt)
        t = obj_or_text if isinstance(obj_or_text, str) else json.dumps(obj_or_text, ensure_ascii=False)
        return {"ok": True, "text": t}
    return llm


def test_judge_parses_and_uses_model_answer(db):
    calls = []
    llm = fixed({"verdict": "partial", "faithful": True, "refusal_ok": True, "reason": "条件が抜けている"}, calls)
    spec = {"q": "質問", "answer": "模範の答え", "keywords": ["k"]}
    j = judge_mod.judge(llm, spec, {"answer": "答え", "citations": []}, db, [])
    assert j == {"verdict": "partial", "faithful": True, "refusal_ok": None, "reason": "条件が抜けている"}  # 断る問でなければ null
    assert "模範の答え" in calls[0] and "言い回し" in judge_mod.JUDGE_SYSTEM and "安全上" in judge_mod.JUDGE_SYSTEM
    judge_mod.judge(llm, {"q": "q", "keywords": ["要点A"]}, {"answer": "a"}, db, [])
    assert "要点A" in calls[1]          # answer が無ければ keywords


def test_judge_refusal_and_retry_then_error(db):
    j = judge_mod.judge(fixed({"verdict": "correct", "faithful": True, "refusal_ok": True, "reason": "x"}),
                        {"q": "q", "expect_refuse": True}, {"answer": "答えられない", "refused": True}, db, [])
    assert j["refusal_ok"] is True
    n = []
    bad = judge_mod.judge(fixed("壊れた", n), {"q": "q"}, {"answer": "a"}, db, [])
    assert bad["verdict"] == "error" and len(n) == 2     # 1回だけやり直す
    seq = iter(["壊れた", json.dumps({"verdict": "wrong", "faithful": False, "refusal_ok": None, "reason": "r"})])
    j2 = judge_mod.judge(lambda s, p: {"ok": True, "text": next(seq)}, {"q": "q"}, {"answer": "a"}, db, [])
    assert j2["verdict"] == "wrong"


def test_gold_ranks():
    assert phases.gold_ranks(["a", "b", "c"], [{"b"}, {"c"}]) == (2, 3)
    assert phases.gold_ranks(["a"], [{"z"}]) == (-1, -1)
    assert phases.gold_ranks(["a"], [{"a"}, {"z"}]) == (1, -1)
    assert phases.gold_ranks(["a"], []) == (None, None)


def test_run_with_judge_and_phases(db_path, domain, fake_llm, tmp_path):
    from ragkit.store import connect
    engine = Engine(connect(db_path), domain, fake_llm())
    qs = run_eval.load_questions(run_eval.ROOT / "eval" / "questions.example.jsonl")
    edb = evaldb.connect(tmp_path / "e.db")
    judge_llm = fixed({"verdict": "correct", "faithful": True, "refusal_ok": True, "reason": "ok"})
    for _ in range(2):   # 同じ設定の run を2回 → 帯が描かれる
        run_eval.run_mode(engine, qs, "adaptive", edb, {"questions": "x", "n": len(qs)}, log=lambda *_: None,
                          judge_llm=judge_llm, judge_model="fake")
    run_eval.run_mode(engine, qs, "normal", edb, log=lambda *_: None)   # 判定なしでも壊れない
    assert edb.execute("SELECT COUNT(*) FROM results WHERE judge_verdict='correct'").fetchone()[0] == 2 * len(qs)
    ph = phases.phase_scores(edb, 1, "dev")
    assert ph["ingest"]["chunks"] >= 8 and ph["ingest"]["warnings"] == 0
    assert ph["answer"]["judge_correct"] == 1.0 and ph["answer"]["judge_score"] == 1.0
    assert 0 <= ph["retrieval"]["recall@5"] <= ph["retrieval"]["recall@10"] <= 1 and ph["retrieval"]["n"] > 0
    assert phases.phase_scores(edb, 3, "dev")["answer"]["judged"] == 0
    assert phases.phase_scores(edb, 1, "heldout")["n"] > 0
    edb.close()
    md, js = tmp_path / "R.md", tmp_path / "s.json"
    s = report_mod.build_report(str(tmp_path / "e.db"), str(md), str(js))
    text = md.read_text(encoding="utf-8")
    assert "フェーズ別" in text and "recall@5" in text and "held-out。率だけ" not in text
    assert set(s["phases"]["adaptive"]) == {"dev", "heldout"}
    out = tmp_path / "d.html"
    phase_dashboard.build_dashboard(str(tmp_path / "e.db"), str(out))
    h = out.read_text(encoding="utf-8")
    assert "<svg" in h and "最小" in h and "http" not in h.replace("http-equiv", "")   # 帯あり・外部読み込みなし


def test_judge_columns_migrate_old_db(tmp_path):
    import sqlite3
    p = tmp_path / "old.db"
    c = sqlite3.connect(p)
    c.executescript("CREATE TABLE runs(id INTEGER PRIMARY KEY, mode TEXT, started_at TEXT, finished_at TEXT, meta_json TEXT);"
                    "CREATE TABLE results(id INTEGER PRIMARY KEY, run_id INTEGER, qid TEXT, split TEXT, tier TEXT, question TEXT,"
                    "correct INTEGER, refuse_ok INTEGER, fail_reason TEXT, evidence_recall REAL, first_hit_step INTEGER,"
                    "tool_calls INTEGER, agent_used INTEGER, sec REAL, answer TEXT, refused INTEGER, payload_json TEXT);"
                    "INSERT INTO results(run_id, qid) VALUES (1,'Q');")
    c.commit()
    c.close()
    db = evaldb.connect(p)
    assert db.execute("SELECT qid, judge_verdict FROM results").fetchone() == ("Q", None)
