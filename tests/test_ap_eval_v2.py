"""評価 v2（T06）: 写しの根拠・繰り返し・使い回し・揺れの幅。claude も API も呼ばない（偽の engine・偽の LLM）。"""
import json
import random
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

import cache
import evaldb
import noise
import phases
import report as report_mod
import scoring
from autopilot.evalrun import evaluate
from autopilot.llm_pool import FakeLLMPool
from autopilot.paths import Paths
from autopilot.stages import Ctx
from autopilot import config as apconfig

Q1_QUOTE = "F-101 が表示されたら、まず吸込み側のバルブが開いているかを確認する"
Q2_QUOTE = "締付トルクは 6.5 N·m である"
Q3_QUOTE = "保証期間は 購入日から 2 年間 である"
BASE_CHUNKS = {
    "a01": ("filler.md", "ZQXJ-alpha-0001 uvw"), "a02": ("filler.md", "ZQXJ-beta-0002 rst"),
    "a03": ("filler.md", "ZQXJ-gamma-0003 opq"), "a04": ("filler.md", "ZQXJ-delta-0004 lmn"),
    "a05": ("filler.md", "ZQXJ-eps-0005 ijk"), "a06": ("filler.md", "ZQXJ-zeta-0006 fgh"),
    "a07": ("filler.md", "ZQXJ-eta-0007 cde"), "a09": ("filler.md", "ZQXJ-iota-0009 abc"),
    "c1": ("guide.md", Q1_QUOTE + "。そのあと電源を入れ直す。"),
    "c2": ("guide.md", Q2_QUOTE + "。ねじの種類は M4。"),
    "c3": ("guide.md", Q3_QUOTE + "。延長は別契約。"),
}
DEV = [
    {"id": "D1", "q": "F-101 が出たら最初に何を確認する？", "answer": "バルブを確認する", "keywords": ["バルブ"],
     "gold": [{"file": "guide", "page": 1, "quote": Q1_QUOTE}]},
    {"id": "D2", "q": "締付トルクはいくつ？", "answer": "6.5 N·m", "keywords": ["6.5"],
     "gold": [{"file": "guide", "page": 1, "quote": Q2_QUOTE}]},
    {"id": "D3", "q": "保証期間は何年？", "answer": "2 年", "keywords": ["2"],
     "gold": [{"file": "guide", "page": 1, "quote": Q3_QUOTE}]},
]


def make_db(chunks: dict) -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE chunks(chunk_id TEXT, file_name TEXT, doc_name TEXT, page_start INT, page_end INT,"
               " heading TEXT, body TEXT)")
    for cid, (fn, body) in chunks.items():
        db.execute("INSERT INTO chunks VALUES(?,?,?,?,?,?,?)", (cid, fn, fn, 1, 1, "", body))
    db.commit()
    return db


def grams(s: str, n: int = 4) -> set:
    s = scoring.norm_quote(s)
    return {s[i:i + n] for i in range(max(1, len(s) - n + 1))}


class FakeEngine:
    """偽の engine。検索 = 4文字の重なり（同点は ID 順）。答えは先頭のチャンクを引用する。"""

    def __init__(self, db, fixed_top=None, agent_qs=(), cite=None, answer_fn=None, extra=None):
        self.db, self.fixed_top, self.agent_qs = db, fixed_top or {}, set(agent_qs)
        self.cite, self.answer_fn, self.extra = cite, answer_fn, extra or {}
        self.n_answers = 0
        self.per_q: dict = {}

    def search_ids(self, q, k=10):
        if q in self.fixed_top:
            ids = [c for c in self.fixed_top[q] if self.db.execute("SELECT 1 FROM chunks WHERE chunk_id=?", (c,)).fetchone()]
            return ids[:k]
        qg = grams(q)
        rows = [(len(qg & grams(b)), cid) for cid, b in self.db.execute("SELECT chunk_id, body FROM chunks")]
        rows.sort(key=lambda t: (-t[0], t[1]))
        return [cid for _, cid in rows[:k]]

    def answer(self, q, mode="adaptive"):
        self.n_answers += 1
        n = self.per_q[q] = self.per_q.get(q, -1) + 1
        ids = self.search_ids(q, 5)
        cid = self.cite(q, ids) if self.cite else ids[0]
        text = self.answer_fn(q, n, self.db) if self.answer_fn else f"答え {q}"
        return {"answer": text, "refused": False, "citations": [{"chunk_id": cid}], "evidence_chunk_ids": ids,
                "first_hit_at": {c: 0 for c in ids}, "agent_used": q in self.agent_qs, "tool_calls": 1,
                "trace": [{"phase": "search"}], **self.extra}


class FakeJudge:
    """verdict_fn(prompt) -> verdict。呼ばれた回数を数える。"""

    def __init__(self, verdict_fn=None):
        self.n = 0
        self.fn = verdict_fn or (lambda p: "correct")

    def __call__(self, system, prompt):
        self.n += 1
        return {"ok": True, "text": json.dumps({"verdict": self.fn(prompt), "faithful": True, "refusal_ok": None,
                                                "reason": "fake"}, ensure_ascii=False)}


@pytest.fixture()
def ctx(tmp_path):
    paths = Paths(tmp_path)
    paths.ensure()
    return Ctx(config=apconfig.build_config({}), paths=paths, state=None, llm=FakeLLMPool(), log=lambda *_: None)


def run(ctx, engine, judge, repeats=3, questions=None, tmp_name="e.db", **kw):
    return evaluate(ctx, "dev", repeats, only_changed=kw.pop("only_changed", True), engine=engine,
                    questions=questions if questions is not None else DEV, judge_llm=judge,
                    edb_path=Path(ctx.paths.root) / tmp_name, **kw)


# ---------------------------------------------------------------- 写しの根拠
def test_quote_gold_survives_rechunk():
    big = make_db({"x1": ("guide.md", "前置き。" + Q1_QUOTE + "。続き。" + Q2_QUOTE + "。")})
    small = make_db({"y1": ("guide.md", "前置き。" + Q1_QUOTE + "。"), "y2": ("guide.md", "続き。" + Q2_QUOTE + "。")})
    g1, g2 = [DEV[0]["gold"][0]], [DEV[1]["gold"][0]]
    assert scoring.resolve_gold(big, g1) == [{"x1"}] and scoring.resolve_gold(big, g2) == [{"x1"}]
    assert scoring.resolve_gold(small, g1) == [{"y1"}] and scoring.resolve_gold(small, g2) == [{"y2"}]
    eng = FakeEngine(small)
    assert phases.gold_ranks(phases.search_ids(eng, DEV[0]["q"]), scoring.resolve_gold(small, g1))[0] == 1


def test_quote_gold_tolerates_whitespace_and_width():
    db = make_db({"c": ("guide.md", "Ｆ-101　が表示されたら、まず\n吸込み側の バルブが開いているかを確認する。")})
    assert scoring.resolve_gold(db, [{"quote": Q1_QUOTE}]) == [{"c"}]
    assert scoring.gold_integrity(db, [{"quote": Q1_QUOTE}]) == 1.0


def test_split_quote_counts_against_integrity():
    half = len(Q1_QUOTE) * 4 // 10
    db = make_db({"p1": ("guide.md", "前置き" + Q1_QUOTE[:half]), "p2": ("guide.md", Q1_QUOTE[half:] + "続き")})
    gold = [{"quote": Q1_QUOTE}]
    assert scoring.gold_integrity(db, gold) == 0.0
    assert scoring.resolve_gold(db, gold) == [{"p2"}]            # 50% 以上が続けて入る方
    mixed = [{"quote": Q1_QUOTE}, {"quote": "x" * 5 + "none"}]
    assert 0.0 <= scoring.gold_integrity(db, mixed) <= 0.5


def test_legacy_heading_gold_still_works():
    db = make_db({"c": ("guide_v1.pdf", "本文")})
    db.execute("UPDATE chunks SET heading='F-101 の対処', page_start=2, page_end=2")
    assert scoring.resolve_gold(db, [{"file": "guide", "page": 2, "heading": "F-101"}, {"chunk_id": "zzz"}, "yyy"]) == [
        {"c"}, {"zzz"}, {"yyy"}]
    assert scoring.gold_integrity(db, [{"file": "guide", "page": 2}]) == 1.0      # quote が無ければ 1.0


# ---------------------------------------------------------------- 点と幅
def test_question_score_table():
    ans = {"answer": "a", "refused": False}
    ref = {"answer": "断る", "refused": True}
    assert scoring.question_point({"expect_refuse": True}, ref) == 1.0
    assert scoring.question_point({"expect_refuse": True}, ans) == 0.0
    assert scoring.question_point({}, ref) == 0.0                                  # 後ゲートが断りに差し替え
    assert scoring.question_point({}, {"answer": None, "error": "x"}) == 0.0
    assert [scoring.question_point({}, ans, {"verdict": v}) for v in ("correct", "partial", "wrong")] == [1.0, 0.5, 0.0]


def test_band_formula_matches_hand_calculation():
    # 例1: n=60、10問が [1,0,1]（標本分散 1/3）・残りは一定。sd_run=sqrt(10/3)/60, band=2√2·sd_run/√3
    pq = {f"q{i}": ([1.0, 0.0, 1.0] if i < 10 else [1.0, 1.0, 1.0]) for i in range(60)}
    assert round(noise.band(pq, 3), 4) == 0.0497
    # 例2: n=40、全問が [1,0.5,0]（分散 0.25）。sd_run=sqrt(10)/40, band=0.1291
    pq = {f"q{i}": [1.0, 0.5, 0.0] for i in range(40)}
    assert round(noise.band(pq, 3), 4) == 0.1291
    # 例3: n=100、20問が [0.5,1,0.5]（分散 1/12）・5問が [1,0,0]（分散 1/3）。Σvar=20/12+5/3=3.3333 → sqrt(3.3333)/100/√3·2√2 = 0.0298
    pq = {f"q{i}": ([0.5, 1.0, 0.5] if i < 20 else ([1.0, 0.0, 0.0] if i < 25 else [0.0, 0.0, 0.0])) for i in range(100)}
    assert round(noise.band(pq, 3), 4) == 0.0298
    assert noise.improved(0.60, 0.50, 0.05) and not noise.improved(0.55, 0.50, 0.05) and not noise.improved(0.5, 0.5, 0.0)


def test_band_floor_is_two_questions():
    steady = {f"q{i}": [1.0, 1.0, 1.0] for i in range(60)}
    assert noise.band(steady, 3) == pytest.approx(2 / 60)
    assert noise.band({f"q{i}": [0.0] * 3 for i in range(100)}, 3, floor_questions=2) == pytest.approx(0.02)
    assert noise.band({}, 3) == 1.0


# ---------------------------------------------------------------- 使い回し
def test_unchanged_input_key_reuses_results_and_makes_zero_calls(ctx):
    eng, j = FakeEngine(make_db(BASE_CHUNKS)), FakeJudge()
    r1 = run(ctx, eng, j)
    assert r1["calls"] == 3 * 3 + 3 and r1["changed_ids"] == ["D1", "D2", "D3"] and r1["score"] == 1.0
    r2 = run(ctx, eng, j)
    assert r2["calls"] == 0 and r2["changed_ids"] == [] and r2["score"] == r1["score"]
    assert eng.n_answers == 9 and j.n == 3


def test_changed_chunk_invalidates_only_affected_questions(ctx):
    db = make_db(BASE_CHUNKS)
    eng, j = FakeEngine(db), FakeJudge()
    run(ctx, eng, j)
    db.execute("UPDATE chunks SET body=? WHERE chunk_id='c2'", (Q2_QUOTE + "。ねじの種類は M5 に変わった。",))
    r = run(ctx, eng, j)
    assert r["changed_ids"] == ["D2"] and r["answer_calls"] == 3


def test_same_answer_and_same_cited_chunks_is_judged_once(ctx):
    eng, j = FakeEngine(make_db(BASE_CHUNKS)), FakeJudge()
    run(ctx, eng, j, repeats=3)
    assert j.n == 3                                  # 3問 × 3回でも、同じ答え・同じ引用は 1問 1回
    run(ctx, eng, j, repeats=3, only_changed=False)  # 答えは取り直すが、判定は使い回す
    assert j.n == 3 and eng.n_answers == 18


def test_same_answer_but_changed_cited_chunk_text_is_rejudged(ctx):
    db = make_db(BASE_CHUNKS)
    eng = FakeEngine(db, cite=lambda q, ids: "c2")
    j = FakeJudge(lambda p: "correct" if "6.5" in p.split("【システムが引用した出典】")[1] else "wrong")
    one = [DEV[1]]
    r1 = run(ctx, eng, j, repeats=1, questions=one)
    assert r1["score"] == 1.0 and j.n == 1
    db.execute("UPDATE chunks SET body=? WHERE chunk_id='c2'", (Q2_QUOTE.replace("6.5", "7.0") + "。",))
    r2 = run(ctx, eng, j, repeats=1, questions=one, only_changed=False)    # 答えの文は同じ・引用チャンクの本文だけ違う
    assert j.n == 2 and r2["score"] == 0.0 and r2["judge_calls"] == 1


def test_same_answer_but_changed_gold_chunk_text_is_rejudged(ctx):
    db = make_db(BASE_CHUNKS)
    eng = FakeEngine(db, cite=lambda q, ids: "a01")       # 引用は変えず、正解チャンクの本文だけ変える
    j = FakeJudge()
    one = [DEV[2]]
    run(ctx, eng, j, repeats=1, questions=one)
    assert j.n == 1
    run(ctx, eng, j, repeats=1, questions=one, only_changed=False)
    assert j.n == 1
    db.execute("UPDATE chunks SET body=? WHERE chunk_id='c3'", (Q3_QUOTE + "。延長は別契約。（改訂 B）",))
    run(ctx, eng, j, repeats=1, questions=one, only_changed=False)
    assert j.n == 2


def test_domain_yaml_change_invalidates_all_answer_keys(ctx):
    eng, j = FakeEngine(make_db(BASE_CHUNKS)), FakeJudge()
    dom = Path(ctx.paths.domain_dir) / "domain.yaml"
    dom.write_text("name: a\n", encoding="utf-8", newline="\n")
    run(ctx, eng, j)
    assert run(ctx, eng, j)["changed_ids"] == []
    dom.write_text("name: a\naliases: []\n", encoding="utf-8", newline="\n")
    assert run(ctx, eng, j)["changed_ids"] == ["D1", "D2", "D3"]


def test_agent_used_question_is_invalidated_by_any_db_change(ctx):
    db = make_db(BASE_CHUNKS)
    eng, j = FakeEngine(db, agent_qs={DEV[2]["q"]}), FakeJudge()
    run(ctx, eng, j)
    assert run(ctx, eng, j)["changed_ids"] == []
    db.execute("UPDATE chunks SET body='ZQXJ-iota-0009 変更した' WHERE chunk_id='a09'")   # 最初の検索に入らないチャンク
    assert run(ctx, eng, j)["changed_ids"] == ["D3"]                                      # 切り替わった問だけ答え直す


def test_reused_answer_is_still_rescored_when_gold_chunk_splits(ctx):
    uq = "冷却ファンは 40 時間ごとに清掃し、フィルターの汚れを必ず取り除く"   # 他のチャンクに無い写し
    cut = len(uq) * 4 // 10
    chunks = {**BASE_CHUNKS, "g1": ("guide.md", "前置き。" + uq + "。続き。")}
    db = make_db(chunks)
    q = "D4 の質問 検索では正解が 7位に落ちる"
    spec = {"id": "D4", "q": q, "keywords": [], "gold": [{"quote": uq}]}
    top = ["a01", "a02", "a03", "a04", "a05", "a06", "g1", "g1b"]
    eng = FakeEngine(db, fixed_top={q: top}, cite=lambda qq, ids: "g1")
    j = FakeJudge()
    r1 = run(ctx, eng, j, repeats=1, questions=[spec])
    with closing(sqlite3.connect(r1["edb_path"])) as e:
        assert e.execute("SELECT integrity, correct FROM results ORDER BY id DESC").fetchone() == (1.0, 1)
    db.execute("DELETE FROM chunks WHERE chunk_id='g1'")
    db.execute("INSERT INTO chunks VALUES('g1','guide.md','guide.md',1,1,'',?)", ("前置き。" + uq[:cut],))
    db.execute("INSERT INTO chunks VALUES('g1b','guide.md','guide.md',1,1,'',?)", (uq[cut:] + "。続き。",))
    r2 = run(ctx, eng, j, repeats=1, questions=[spec])
    assert r2["answer_calls"] == 0 and r2["changed_ids"] == []            # 答えは使い回す
    with closing(sqlite3.connect(r2["edb_path"])) as e:
        integ, correct, rank_all = e.execute("SELECT integrity, correct, rank_all FROM results ORDER BY id DESC").fetchone()
    assert integ == 0.0 and correct == 0 and rank_all == 8                # 採点は変わる（割れた・引用がずれた）


# ---------------------------------------------------------------- 揺れの幅・点
def test_full_reeval_cycle_uses_larger_of_two_bands(ctx):
    pq = {f"q{i}": [1.0, 0.4, 0.7] for i in range(60)}
    assert noise.band(pq, 3) == pytest.approx(0.0632, abs=1e-4)
    assert noise.band(pq, 3, full_reeval=True) == pytest.approx(2 * 2 ** 0.5 * 0.3 / 3 ** 0.5, abs=1e-4)
    qs = [{"id": f"Q{i:02d}", "q": f"F-101 の確認 {i}", "keywords": [], "gold": [{"quote": Q1_QUOTE}]} for i in range(12)]
    eng = FakeEngine(make_db(BASE_CHUNKS), answer_fn=lambda q, n, db: f"回{n}")   # 全問が同じ回で同じ点になる
    j = FakeJudge(lambda p: {"回0": "correct", "回1": "wrong", "回2": "partial"}[
        next(t for t in ("回0", "回1", "回2") if f"【システムの答え】{t}" in p)])
    r = run(ctx, eng, j, questions=qs)
    indep = noise.band(r["per_question"], 3, 2)
    assert r["band"] > indep + 0.1 and r["band"] == pytest.approx(noise.band(r["per_question"], 3, 2, full_reeval=True))


def test_scores_with_and_without_quarantine_are_both_returned(ctx):
    eng = FakeEngine(make_db(BASE_CHUNKS))
    j = FakeJudge(lambda p: "wrong" if "保証期間" in p.split("【システムの答え】")[0] else "correct")
    r = run(ctx, eng, j, repeats=1, quarantine_ids={"D3"})
    assert r["n"] == 2 and r["n_quarantined"] == 1 and r["quarantined_ids"] == ["D3"]
    assert r["score"] == 1.0 and r["score_quarantine_zero"] == pytest.approx(2 / 3)
    assert "D3" not in r["per_question"] and eng.n_answers == 2


def test_sqlite_connections_are_closed(ctx):
    eng, j = FakeEngine(make_db(BASE_CHUNKS)), FakeJudge()
    r = run(ctx, eng, j, repeats=1)
    Path(r["edb_path"]).unlink()                      # Windows: 掴まれていれば PermissionError
    r = run(ctx, FakeEngine(make_db(BASE_CHUNKS)), j, repeats=1, tmp_name="e2.db")
    Path(r["edb_path"]).unlink()


def _measure(rng, truth, flip=0.1, repeats=3):
    return {i: [(1.0 - t if rng.random() < flip else t) for _ in range(repeats)] for i, t in enumerate(truth)}


def _mean(pq):
    return sum(sum(v) / len(v) for v in pq.values()) / len(pq)


def test_noop_change_false_keep_rate():
    """A5: 効果のない直しを 50周。偽の LLM が 10% でひっくり返す。誤った「残す」は 3回以下（種は固定）。
    残したら新しい最良に置き換える（S7 と同じ）。"""
    rng = random.Random(20261129)
    truth = [1.0] * 30 + [0.0] * 30
    best = _mean(_measure(rng, truth))
    keeps = 0
    for _ in range(50):
        pq = _measure(rng, truth)
        if noise.improved(_mean(pq), best, noise.band(pq, 3, 2)):
            keeps += 1
            best = _mean(pq)
    assert keeps <= 3


def test_real_gain_of_five_questions_is_kept(ctx):
    qs = [{"id": f"Q{i:02d}", "q": f"F-101 の確認 {i}", "keywords": [], "gold": [{"quote": Q1_QUOTE}]} for i in range(60)]
    fixed = {f"Q{i:02d}" for i in range(5)}
    state = {"after": False}

    def fn(q, n, db):
        qid = next(x["id"] for x in qs if x["q"] == q)
        return "ok" if (qid not in fixed or state["after"]) else "ng"
    eng = FakeEngine(make_db(BASE_CHUNKS), answer_fn=fn)
    j = FakeJudge(lambda p: "wrong" if "【システムの答え】ng" in p else "correct")
    before = run(ctx, eng, j, questions=qs)
    state["after"] = True
    after = run(ctx, eng, j, questions=qs, only_changed=False)
    assert after["score"] - before["score"] == pytest.approx(5 / 60)
    assert noise.improved(after["score"], before["score"], noise.band(after["per_question"], 3, 2))


# ---------------------------------------------------------------- 切り替え・レポート・DB
def _put(edb, run_id, qid, split, score, agent, mode_row=0):
    spec = {"id": qid, "q": f"{qid} の質問", "split": split}
    m = {"correct": score >= 1, "refuse_ok": True, "evidence_recall": 1.0, "first_hit_step": 0, "fail_reason": None}
    rid = evaldb.save_result(edb, run_id, spec, {"answer": "a", "agent_used": agent, "tool_calls": 1}, m)
    evaldb.save_extra(edb, rid, score=score, repeat=0)


def test_switch_precision_recall_from_normal_and_agent_runs(tmp_path):
    with closing(evaldb.connect(tmp_path / "e.db")) as db:
        n, a, ad = (evaldb.start_run(db, m) for m in ("normal", "agent", "adaptive"))
        # 要る問 = エージェントの方が点が高い: Q1・Q2・Q3。切り替えた問: Q1・Q2・Q4
        for qid, ns, as_, sw in [("Q1", 0, 1, True), ("Q2", 0.5, 1, True), ("Q3", 0, 1, False), ("Q4", 1, 1, True), ("Q5", 1, 1, False)]:
            _put(db, n, qid, "dev", ns, False)
            _put(db, a, qid, "dev", as_, True)
            _put(db, ad, qid, "dev", as_, sw)
        sq = phases.switch_quality(db, n, a, ad)
        assert sq["precision"] == pytest.approx(2 / 3) and sq["recall"] == pytest.approx(2 / 3)
        ph = phases.phase_scores(db, ad, "dev", normal_run=n, agent_run=a)
        assert ph["switch"]["precision"] == pytest.approx(2 / 3) and phases.phase_table(ph)


def _brief_world(ctx, tmp_path, extra=None):
    held = [{"id": "H001", "q": "HELDOUT-SECRET の質問", "keywords": [], "gold": [{"quote": Q1_QUOTE}]}]
    eng = FakeEngine(make_db(BASE_CHUNKS), extra=extra)
    j = FakeJudge(lambda p: "wrong" if "保証期間" in p.split("【システムの答え】")[0] else "correct")
    edb = tmp_path / "shared.db"
    evaluate(ctx, "heldout", 1, engine=eng, questions=held, judge_llm=j, edb_path=edb)
    r = evaluate(ctx, "dev", 1, engine=eng, questions=DEV, judge_llm=j, edb_path=edb)
    return edb, r


def test_brief_includes_precomputed_search_ranks_and_gate_results(ctx, tmp_path):
    edb, r = _brief_world(ctx, tmp_path, extra={"pre_gate": ["rule-x"], "post_gate": ["cite-missing"],
                                               "sufficiency": {"sufficient": False, "missing": "年数"}})
    out = tmp_path / "work" / "IMPROVE_BRIEF.md"
    text = report_mod.build_improve_brief(str(edb), DEV, out, "② 検索", warnings=[{"kind": "too_short", "chunk_id": "a01"}])
    assert out.read_text(encoding="utf-8") == text
    assert "D3" in text and "正解1: 1位" in text and "1.c3" in text
    assert "rule-x" in text and "cite-missing" in text and "年数" in text and "too_short" in text and "② 検索" in text


def test_brief_contains_dev_only(ctx, tmp_path):
    edb, _ = _brief_world(ctx, tmp_path)
    with closing(sqlite3.connect(edb)) as db:
        assert db.execute("SELECT COUNT(*) FROM results WHERE split='heldout'").fetchone()[0] == 1
    text = report_mod.build_improve_brief(str(edb), DEV, tmp_path / "b.md", "④ 答え")
    assert "H001" not in text and "HELDOUT-SECRET" not in text and "D3" in text


def test_old_evaldb_migrates(tmp_path):
    p = tmp_path / "old.db"
    with closing(sqlite3.connect(p)) as old:
        old.executescript("""CREATE TABLE runs(id INTEGER PRIMARY KEY AUTOINCREMENT, mode TEXT NOT NULL, started_at TEXT NOT NULL,
            finished_at TEXT, meta_json TEXT);
            CREATE TABLE results(id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL, qid TEXT NOT NULL, split TEXT,
            tier TEXT, question TEXT, correct INTEGER, refuse_ok INTEGER, fail_reason TEXT, evidence_recall REAL,
            first_hit_step INTEGER, tool_calls INTEGER, agent_used INTEGER, sec REAL, answer TEXT, refused INTEGER, payload_json TEXT);
            CREATE TABLE steps(id INTEGER PRIMARY KEY AUTOINCREMENT, result_id INTEGER NOT NULL, step_no INTEGER, tool TEXT,
            args_json TEXT, chunk_ids TEXT, sec REAL, detail_json TEXT);
            INSERT INTO runs(mode, started_at) VALUES('adaptive','2026-01-01');
            INSERT INTO results(run_id, qid, split, correct, agent_used, tool_calls) VALUES(1,'Q1','dev',1,0,1);""")
        old.commit()
    with closing(evaldb.connect(p)) as db:
        cols = {r[1] for r in db.execute("PRAGMA table_info(results)")}
        assert {"repeat", "input_key", "integrity", "score"} <= cols
        assert db.execute("SELECT qid, repeat, score FROM results").fetchone() == ("Q1", None, None)
        ph = phases.phase_scores(db, 1, "dev")
        assert ph["n"] == 1 and ph["ingest"]["integrity"] is None
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"answer_cache", "judge_cache"} <= tables
