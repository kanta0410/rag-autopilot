"""評価: 採点・eval.db・REPORT.md（held-out を出さない）・質問セットの実行・チャンク確認。"""
import json
import sqlite3

import pytest

import evaldb
import report as report_mod
import run_eval
import scoring
from ragkit.inspect_chunks import check_chunks
from ragkit.rag import Engine


# ---- 採点
def test_keywords_ok():
    assert scoring.keywords_ok("トルクは 6.5 N·m です", ["6.5"])
    assert not scoring.keywords_ok("トルクは 6.5", ["6.5", "N·m"])
    assert scoring.keywords_ok("なんでも", [])


def test_resolve_gold_survives_rechunk(db):
    sets = scoring.resolve_gold(db, [{"file": "pump_guide", "page": 2, "heading": "F-101"}, {"chunk_id": "zzz"}])
    assert len(sets[0]) == 1 and sets[1] == {"zzz"}


def result(**kw):
    base = {"answer": "6.5 N·m です", "refused": False, "citations": [{"chunk_id": "c1"}], "evidence_chunk_ids": ["c1", "c2"],
            "first_hit_at": {"c1": 0, "c2": 2}, "agent_used": False}
    return {**base, **kw}


def test_score_correct_and_failure_reasons():
    spec = {"keywords": ["6.5"]}
    gold = [{"c1"}]
    assert scoring.score_row(result(), spec, gold)["correct"] is True
    assert scoring.score_row(result(answer="不明"), spec, gold)["fail_reason"] == "正解の要点が答えに無い"
    assert scoring.score_row(result(citations=[{"chunk_id": "c9"}]), spec, gold)["fail_reason"] == "根拠チャンクを引用していない"
    assert scoring.score_row(result(refused=True), spec, gold)["fail_reason"] == "断りすぎ"


def test_score_expect_refuse():
    spec = {"expect_refuse": True}
    assert scoring.score_row(result(refused=True, answer="断り"), spec, [])["correct"] is True
    assert scoring.score_row(result(), spec, [])["fail_reason"] == "答えてはいけない質問に答えた"


def test_first_hit_step_and_buckets():
    fh = {"a": 0, "b": 3}
    assert scoring.first_hit_step(fh, [{"a"}]) == 0
    assert scoring.first_hit_step(fh, [{"a"}, {"b"}]) == 3
    assert scoring.first_hit_step(fh, [{"zzz"}]) == scoring.MISSING
    assert scoring.first_hit_step(fh, []) is None
    assert scoring.bucket(0, False) == "一発（エージェント不要）" and scoring.bucket(3, True) == "手3"
    assert scoring.bucket(scoring.MISSING, True) == "届かず"


# ---- eval.db
def test_eval_db_roundtrip(tmp_path):
    db = evaldb.connect(tmp_path / "e.db")
    rid = evaldb.start_run(db, "adaptive", {"n": 1})
    spec = {"id": "Q1", "q": "質問", "tier": 2, "split": "dev"}
    res = result(tool_calls=2, agent_used=True, sec=1.5, trace=[{"step": 1, "tool": "search", "chunk_ids": ["c1"], "args": {"query": "q"}},
                                                               {"step": 2, "type": "sufficiency"}])
    m = scoring.score_row(res, {"keywords": ["6.5"]}, [{"c1"}])
    evaldb.save_result(db, rid, spec, res, m)
    evaldb.finish_run(db, rid)
    assert db.execute("SELECT COUNT(*) FROM results").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM steps").fetchone()[0] == 2
    r = db.execute("SELECT split, tier, correct, agent_used, tool_calls FROM results").fetchone()
    assert r == ("dev", "2", 1, 1, 2)
    assert db.execute("SELECT finished_at FROM runs").fetchone()[0]


# ---- 実行とレポート
def test_run_eval_and_report(db_path, domain, fake_llm, tmp_path):
    from ragkit.store import connect
    engine = Engine(connect(db_path), domain, fake_llm())
    qs = run_eval.load_questions(run_eval.ROOT / "eval" / "questions.example.jsonl")
    assert {q["split"] for q in qs} == {"dev", "heldout"}
    edb = evaldb.connect(tmp_path / "e.db")
    for mode in ("normal", "adaptive"):
        run_eval.run_mode(engine, qs, mode, edb, log=lambda *_: None)
    edb.close()
    out_md, out_json = tmp_path / "REPORT.md", tmp_path / "s.json"
    s = report_mod.build_report(str(tmp_path / "e.db"), str(out_md), str(out_json))
    md = out_md.read_text(encoding="utf-8")
    for needle in ("正解率", "エージェント切替率", "段階別", "何手目で届いたか", "方式の比較", "normal", "adaptive"):
        assert needle in md
    assert s["modes"]["adaptive"]["n"] == len(qs)
    assert json.loads(out_json.read_text(encoding="utf-8"))["primary"] == "adaptive"
    # 偽 LLM は先頭の資料を引用するだけ。断る問（D07/D08）はゲートで断れて正解になる
    rows = {r[0]: r[1] for r in sqlite3.connect(tmp_path / "e.db").execute("SELECT qid, correct FROM results WHERE run_id=2")}
    assert rows["D07"] == 1 and rows["D08"] == 1


def test_report_hides_heldout_question_text(tmp_path):
    db = evaldb.connect(tmp_path / "e.db")
    rid = evaldb.start_run(db, "adaptive")
    for qid, split in (("D1", "dev"), ("H1", "heldout")):
        spec = {"id": qid, "q": f"秘密の質問{qid}", "tier": 1, "split": split}
        res = {"answer": "違う", "refused": False, "citations": [], "evidence_chunk_ids": [], "first_hit_at": {}}
        evaldb.save_result(db, rid, spec, res, scoring.score_row(res, {"keywords": ["正解"]}, []))
    db.close()
    md_path = tmp_path / "R.md"
    report_mod.build_report(str(tmp_path / "e.db"), str(md_path))
    md = md_path.read_text(encoding="utf-8")
    assert "秘密の質問D1" in md                       # dev の不正解は中身を書く
    assert "秘密の質問H1" not in md and "H1" not in md   # held-out の質問・IDは出さない
    row = next(ln for ln in md.splitlines() if ln.startswith("| adaptive |"))
    assert "| 1 |" in row                                # 問数は dev の1問だけ（held-out を混ぜない）
    md2_path = tmp_path / "R2.md"
    s = report_mod.build_report(str(tmp_path / "e.db"), str(md2_path), None, "adaptive", show_heldout=True)
    assert "| heldout | 1 |" in md2_path.read_text(encoding="utf-8")
    assert s["modes"]["adaptive"]["splits"]["heldout"]["n"] == 1   # summary.json には held-out も入る（スクリプト専用）


def test_load_questions_split_filter_and_comments(tmp_path):
    p = tmp_path / "q.jsonl"
    p.write_text('# comment\n{"id":"a","q":"x","split":"dev"}\n{"id":"b","q":"y","split":"heldout"}\n{"id":"c","q":"z"}\n', encoding="utf-8")
    assert [q["id"] for q in run_eval.load_questions(p, "dev")] == ["a", "c"]
    assert [q["id"] for q in run_eval.load_questions(p, "heldout")] == ["b"]


def test_run_mode_survives_exception(db_path, domain, tmp_path):
    from ragkit.store import connect

    class Boom(Engine):
        def answer(self, *a, **k):
            raise RuntimeError("boom")
    engine = Boom(connect(db_path), domain, None)
    edb = evaldb.connect(tmp_path / "e.db")
    run_eval.run_mode(engine, [{"id": "Q", "q": "x", "keywords": ["y"], "split": "dev"}], "adaptive", edb, log=lambda *_: None)
    assert edb.execute("SELECT correct FROM results").fetchone()[0] == 0


# ---- チャンク確認
def test_inspect_clean_on_sample(db, domain):
    res = check_chunks(db, domain)
    assert res["warnings"] == [] and res["stats"]["chunks"] >= 8


def test_inspect_flags_problems(tmp_path, domain, sample_pdf_dir):
    from ragkit.domain import Domain
    from ragkit.store import connect, ingest
    bad = Domain(code_patterns=[{"kind": "x", "pattern": "ZZZ-\\d+"}], max_chunk_chars=10**6)   # 分割が効かない・コードが取れない
    out = str(tmp_path / "b.db")
    ingest(str(sample_pdf_dir), bad, out)
    kinds = {w["kind"] for w in check_chunks(connect(out), bad)["warnings"]}
    assert "no_codes_doc" in kinds
    db = connect(out)
    db.execute("DELETE FROM chunks WHERE page_start=2 AND doc_id LIKE '01%'")
    db.commit()
    assert "page_gap" in {w["kind"] for w in check_chunks(db, bad)["warnings"]}


def test_keywords_ok_alternatives_with_pipe():
    from scoring import keywords_ok
    assert keywords_ok("期限は2026年4月20日です", ["2026-04-20|2026年4月20日"])
    assert not keywords_ok("期限は5月です", ["2026-04-20|2026年4月20日"])
    assert keywords_ok("4.8 A以下", ["4.8"])
