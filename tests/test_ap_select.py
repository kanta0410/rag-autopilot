"""T10: S4 チャンク選びと S5 型選び。claude も API も呼ばない（偽の LLM・偽の評価）。架空の資料だけ。"""
import json
import shutil
from pathlib import Path

import pytest
import yaml

from autopilot import chunk_select, mode_select, vault
from autopilot import config as apconfig
from autopilot.llm_pool import FakeLLMPool
from autopilot.paths import Paths
from autopilot.stages import Ctx
from autopilot.state import State

ROOT = Path(__file__).resolve().parents[1]
HELD_SENTENCE = "保管庫にだけある held-out の質問文ひまわり特別号"
GUIDE = ("# 使い方\n\n## 起動\n\nF-101 が表示されたら、まず吸込み側のバルブが開いているかを確認する。\n\n"
         "## 保証\n\n保証期間は 購入日から 2 年間 である。\n")
LEDGER = "# 台帳\n\n| 機体 | 期限 |\n|---|---|\n| HP-200-A | 2027-01-31 |\n| HP-200-B | 2027-02-28 |\n"


def jtext(x):
    return json.dumps(x, ensure_ascii=False)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(vault, "_VAULTS_ROOT", tmp_path / "vaults")
    monkeypatch.setattr(vault, "_ACTIVE", None)
    vault.init_vault(tmp_path / "repo")
    vault.put_heldout([{"id": "H1", "q": HELD_SENTENCE, "answer": "x", "gold": [], "expect_refuse": True}])
    root = tmp_path / "repo"
    paths = Paths(root)
    paths.ensure()
    docs = root / "data" / "docs"
    docs.mkdir(parents=True)
    (docs / "guide.md").write_text(GUIDE, encoding="utf-8", newline="\n")
    (docs / "ledger.md").write_text(LEDGER, encoding="utf-8", newline="\n")
    shutil.copy(ROOT / "domain" / "example.yaml", paths.domain_dir / "example.yaml")
    paths.eval_dir.mkdir(parents=True, exist_ok=True)

    def dev_rows(n=6):
        rows = [{"id": f"D{i}", "q": f"開発用の質問その{i}", "answer": "a", "keywords": ["a"], "qtype": "fact",
                 "expect_refuse": False,
                 "gold": [{"file": "guide.md", "page": 1, "quote": "F-101 が表示されたら、まず吸込み側のバルブが開いているかを確認する"}]}
                for i in range(n)]
        (paths.eval_dir / "questions.dev.jsonl").write_text("".join(jtext(r) + "\n" for r in rows), encoding="utf-8",
                                                            newline="\n")
        return rows

    def make_ctx(script=None, cfg=None):
        c = apconfig.build_config(cfg or {})
        pool = FakeLLMPool(script or {})
        return Ctx(config=c, paths=paths, state=State(paths.state_file), llm=pool, log=lambda m: None)

    return paths, dev_rows, make_ctx


def cand(name, unit="heading", max_chars=500):
    return {"name": name, "why": "テスト用", "policy": {"version": 1, "default": {"unit": unit, "max_chars": max_chars}}}


def fake_score(score, n=20):
    return {"n": n, "recall@5": score, "recall@10": score, "mrr": score, "integrity": 1.0, "score": score,
            "chunks": 10, "warnings": 0, "per_question": {}, "missed": [
                {"id": "D0", "q": "外した質問", "quote": "外した根拠", "rank_first": 7, "rank_all": 7, "integrity": 1.0,
                 "gold_chunks": ["g-p1-1"]}]}


@pytest.fixture()
def fakes(monkeypatch):
    """取り込みは空の DB ファイルを作るだけ・評価は表の点を返す。"""
    table: dict = {}

    def ingest(ctx, policy, out, policy_file):
        chunk_select.write_policy(policy_file, policy)
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_bytes(b"x")
        return {}

    def ev(ctx, db_path, dev):
        name = Path(db_path).parent.name
        return fake_score(table.get(name, 0.5))

    monkeypatch.setattr(chunk_select, "ingest_policy", ingest)
    monkeypatch.setattr(chunk_select, "evaluate_retrieval", ev)
    return table


def summary(paths):
    return json.loads((paths.ap / "chunk_select.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- S4
def test_baselines_c0_c1_always_included(env):
    """本物の取り込み（hash 埋め込み）で、C0・C1 が必ず作られ点がつく。方針役の案が空でも進む。"""
    paths, dev_rows, make_ctx = env
    dev_rows()
    ctx = make_ctx({"chunk_planner": lambda s, p: {"candidates": []}})
    res = chunk_select.run(ctx)
    assert res.status == "done"
    s = summary(paths)
    assert {"c0-default", "c1-fixed400"} <= set(s["candidates"])
    for n in ("c0-default", "c1-fixed400"):
        assert (paths.ap / "candidates" / n / "scores.json").exists()
        assert 0.0 <= s["candidates"][n]["score"] <= 1.0
    assert s["selected"] == "c0-default"           # 候補が同じなら単純な C0
    assert (paths.domain_dir / "chunking.yaml").exists()


def test_invalid_candidate_is_skipped_not_fatal(env, fakes):
    paths, dev_rows, make_ctx = env
    dev_rows(20)
    bad = {"name": "c-bad", "policy": {"version": 1, "default": {"unit": "nonsense"}}}
    unknown = {"name": "c-key", "policy": {"version": 1, "default": {"mystery": 1}}}
    ctx = make_ctx({"chunk_planner": lambda s, p: {"candidates": [bad, unknown, cand("c2-good")]}})
    res = chunk_select.run(ctx)
    assert res.status == "done"
    s = summary(paths)
    assert "c2-good" in s["candidates"]
    assert {x["name"] for x in s["skipped"]} >= {"c-bad", "c-key"}
    assert all(x["reason"].startswith("invalid") for x in s["skipped"] if x["name"] in ("c-bad", "c-key"))


def test_score_formula():
    assert chunk_select.score_formula(1, 1, 1, 1) == pytest.approx(1.0)
    assert chunk_select.score_formula(0.5, 0.25, 1.0, 0.75) == pytest.approx(0.5 * 0.5 + 0.2 * 0.25 + 0.2 * 1.0 + 0.1 * 0.75)
    assert chunk_select.score_formula(0, 0, 0, 1) == pytest.approx(0.1)


def test_keeps_c0_when_gain_under_two_questions(env, fakes):
    paths, dev_rows, make_ctx = env
    dev_rows(20)
    fakes.update({"c0-default": 0.50, "c2-a": 0.50 + 1.5 / 20})      # 差 = 1.5 問分
    ctx = make_ctx({"chunk_planner": lambda s, p: {"candidates": [cand("c2-a")]}})
    chunk_select.run(ctx)
    s = summary(paths)
    assert s["selected"] == "c0-default"
    assert s["gain_questions"] == pytest.approx(1.5)
    assert yaml.safe_load((paths.domain_dir / "chunking.yaml").read_text(encoding="utf-8"))["name"] == "c0-default"


def test_picks_best_when_gain_two_or_more(env, fakes):
    paths, dev_rows, make_ctx = env
    dev_rows(20)
    fakes.update({"c0-default": 0.50, "c2-a": 0.55, "c3-b": 0.50 + 2.5 / 20})
    ctx = make_ctx({"chunk_planner": lambda s, p: {"candidates": [cand("c2-a", max_chars=300), cand("c3-b", max_chars=400)]}})
    chunk_select.run(ctx)
    s = summary(paths)
    assert s["selected"] == "c3-b"
    assert s["gain_questions"] == pytest.approx(2.5)
    written = yaml.safe_load((paths.domain_dir / "chunking.yaml").read_text(encoding="utf-8"))
    assert written["name"] == "c3-b" and written["default"]["max_chars"] == 400


def test_no_llm_calls_during_candidate_scoring(env, fakes):
    paths, dev_rows, make_ctx = env
    dev_rows(20)
    fakes.update({"c0-default": 0.5, "c2-a": 0.9})
    ctx = make_ctx({"chunk_planner": lambda s, p: {"candidates": [cand("c2-a")]}})
    chunk_select.run(ctx)
    calls = ctx.llm.calls
    assert 1 <= len(calls) <= 2
    assert {c["role"] for c in calls} == {"chunk_planner"}


def test_max_two_rounds_and_seven_candidates(env, fakes, monkeypatch):
    paths, dev_rows, make_ctx = env
    dev_rows(20)
    counter = {"n": 0}

    def planner(system, prompt):
        out = []
        for _ in range(5):
            counter["n"] += 1
            out.append(cand(f"c-{counter['n']}", max_chars=100 + counter["n"] * 10))
        return {"candidates": out}

    ev_orig = chunk_select.evaluate_retrieval

    def rising(ctx, db_path, dev):
        r = ev_orig(ctx, db_path, dev)
        name = Path(db_path).parent.name
        k = int(name.split("-")[1]) if name.startswith("c-") else 0
        return fake_score(min(0.99, 0.5 + 0.06 * k)) if k else r

    monkeypatch.setattr(chunk_select, "evaluate_retrieval", rising)
    ctx = make_ctx({"chunk_planner": planner})
    chunk_select.run(ctx)
    s = summary(paths)
    assert len(ctx.llm.calls) == 2
    assert len(s["candidates"]) <= 7
    assert len(s["candidates"]) == 7        # 2 基準 + 3 + 2
    assert s["rounds"] == 2


def test_planner_never_sees_heldout(env, fakes):
    paths, dev_rows, make_ctx = env
    dev_rows(20)
    fakes.update({"c0-default": 0.5, "c2-a": 0.9})
    ctx = make_ctx({"chunk_planner": lambda s, p: {"candidates": [cand("c2-a"), cand("c3-b", max_chars=300)]}})
    chunk_select.run(ctx)
    assert len(ctx.llm.calls) == 2
    for c in ctx.llm.calls:
        assert HELD_SENTENCE not in c["prompt"] and HELD_SENTENCE not in c["system"]
    first, second = ctx.llm.calls
    assert "開発用の質問その" not in first["prompt"]     # 1周目は質問文を見せない
    assert "外した質問" in second["prompt"]              # 2周目は外した dev を見せる
    assert not any(HELD_SENTENCE in p.read_text(encoding="utf-8", errors="ignore")
                   for p in paths.ap.rglob("*") if p.is_file())


def test_unselected_candidate_dbs_are_deleted_scores_kept(env, fakes):
    paths, dev_rows, make_ctx = env
    dev_rows(20)
    fakes.update({"c0-default": 0.5, "c2-a": 0.9})
    ctx = make_ctx({"chunk_planner": lambda s, p: {"candidates": [cand("c2-a")]}})
    chunk_select.run(ctx)
    cdir = paths.ap / "candidates"
    assert summary(paths)["selected"] == "c2-a"
    assert (cdir / "c2-a" / "rag.db").exists()
    for n in ("c0-default", "c1-fixed400"):
        assert not (cdir / n / "rag.db").exists()
        assert (cdir / n / "scores.json").exists() and (cdir / n / "chunking.yaml").exists()


# ---------------------------------------------------------------- S5
def test_mode_table_rows_1_to_4():
    d1 = mode_select.decide(0.95, 1, None, 3.0, 12)
    assert (d1["row"], d1["mode"], d1["label"]) == (1, "normal", "normal")
    d2 = mode_select.decide(0.60, 3, 0.70, 3.0, 12)
    assert (d2["row"], d2["mode"], d2["label"]) == (2, "adaptive", "adaptive")
    d3 = mode_select.decide(0.60, 3, 0.40, 5.0, 12)
    assert (d3["row"], d3["mode"], d3["label"]) == (3, "agent", "agent")
    d4 = mode_select.decide(0.60, 1, 0.40, 5.0, 12)
    assert (d4["row"], d4["label"]) == (4, "adaptive（差なし）") and d4["mode"] == "adaptive"
    d4b = mode_select.decide(0.60, 3, 0.40, 20.0, 12)      # 呼び出しが上限超え → 行 4
    assert d4b["row"] == 4
    assert mode_select.decide(0.90, 1, None, 1, 12)["row"] == 1     # 境界: 0.90 は通常


def install_mode_fakes(monkeypatch, paths, normal, agent, recall=0.8, n=12, avg_tools=3.0):
    """normal・agent: {問の番号: 点}。agent に無い問は normal と同じ点。"""
    runs = {"n": 0}

    def evaluate(ctx, split, repeats, mode=None, only_changed=True, **kw):
        runs["n"] += 1
        qs = kw["questions"]
        src = normal if mode == "normal" else {**normal, **agent} if mode == "agent" else normal
        pq = {q["id"]: [src[q["id"]]] for q in qs}
        means = [v[0] for v in pq.values()]
        return {"score": sum(means) / len(means), "n": len(pq), "per_question": pq, "run_id": runs["n"],
                "phases": {"switch": {"avg_tools": avg_tools}}, "mode": mode}

    monkeypatch.setattr(mode_select, "_evaluate", evaluate)
    monkeypatch.setattr(mode_select, "_resolve_db", lambda ctx: Path("dummy.db"))
    monkeypatch.setattr(mode_select, "_ranks", lambda ctx, db, dev: {q["id"]: 1 for q in dev})
    monkeypatch.setattr(mode_select, "_switch_stats",
                        lambda edb, nr, ar, dr: {"precision": 0.7, "recall": recall, "needed": 5, "switched": 6})


def test_mode_decision_json_records_numbers_and_row(env, monkeypatch):
    paths, dev_rows, make_ctx = env
    rows = dev_rows(12)
    normal = {f"D{i}": (0.0 if i < 6 else 1.0) for i in range(12)}
    agent = {f"D{i}": 1.0 for i in range(5)}                   # 5問が直る
    install_mode_fakes(monkeypatch, paths, normal, agent, recall=0.8)
    res = mode_select.run(make_ctx())
    assert res.status == "done" and res.outputs["mode"] == "adaptive"
    raw = (paths.ap / "mode_decision.json").read_text(encoding="utf-8")
    d = json.loads(raw)
    assert d["measured"] is True and d["row"] == 2 and d["mode"] == "adaptive"
    nums = d["numbers"]
    assert (nums["fixed"], nums["broken"], nums["net_gain"]) == (5, 0, 5)
    assert nums["switch_recall"] == 0.8 and nums["normal_score"] == pytest.approx(0.5)
    assert nums["thresholds"] == {"normal_ok": 0.9, "net_min": 2, "switch_recall_min": 0.6}
    assert not any(r["q"] in raw for r in rows)                 # 質問文は書かない


def test_runtime_yaml_written_via_save_runtime_and_loaded_by_load_runtime(env, monkeypatch):
    paths, dev_rows, make_ctx = env
    dev_rows(12)
    normal = {f"D{i}": 1.0 for i in range(12)}                  # 全問満点・純増 0 → 行 1 → normal
    install_mode_fakes(monkeypatch, paths, normal, {})
    calls = []
    real_save = apconfig.save_runtime
    monkeypatch.setattr(apconfig, "save_runtime", lambda p, d: (calls.append(dict(d)), real_save(p, d))[1])
    res = mode_select.run(make_ctx())
    assert res.outputs["mode"] == "normal"
    assert calls == [{"mode": "normal"}]
    assert paths.runtime_file.exists()
    assert apconfig.load_runtime(paths) == {"mode": "normal", "answer_model": "haiku"}


def test_mode_unmeasured_falls_back_to_adaptive(env, monkeypatch):
    paths, dev_rows, make_ctx = env
    dev_rows(12)
    install_mode_fakes(monkeypatch, paths, {f"D{i}": 1.0 for i in range(12)}, {})

    def boom(*a, **k):
        raise RuntimeError("評価が落ちた")

    monkeypatch.setattr(mode_select, "_evaluate", boom)
    res = mode_select.run(make_ctx())
    assert res.status == "fallback"
    d = json.loads((paths.ap / "mode_decision.json").read_text(encoding="utf-8"))
    assert d["measured"] is False and "未測定" in d["reason"] and d["mode"] == "adaptive"
    assert apconfig.load_runtime(paths)["mode"] == "adaptive"
