"""S3 質問づくり（T09）。claude も API も呼ばない（FakeLLMPool）。埋め込みは hash（conftest）。"""
import hashlib
import json
import re
from pathlib import Path

import pytest

from autopilot import qgen, vault
from autopilot import config as apconfig
from autopilot.llm_pool import FakeLLMPool
from autopilot.paths import Paths
from autopilot.stages import Ctx
from autopilot.state import State
from ragkit.embed import get_embedder

DOCS = {"pump-guide": "pump_guide.md", "notices": "notices.md"}
PICK_RE = re.compile(r"\[(\d)\] file=(\S+) page=(\d+)\n(.*?)(?=\n\[\d\] file=|\n\n## |\Z)", re.S)


def _tok(n) -> str:
    return hashlib.md5(str(n).encode()).hexdigest()[:10]


def make_corpus(paths: Paths) -> None:
    paths.ensure()
    paths.extract_dir.mkdir(parents=True, exist_ok=True)
    docs = []
    for doc_id, fn in DOCS.items():
        lines = []
        for p in range(1, 5):
            for k in range(2):
                text = f"{doc_id} 第{p}節の{k}番目の説明。固有の語は {_tok(doc_id + str(p) + str(k))} と {_tok(p * 7 + k)} である。"
                kind = "table" if k == 1 else "paragraph"
                lines.append(json.dumps({"kind": kind, "text": text, "page": p, "level": 0, "number": None}, ensure_ascii=False))
        (paths.extract_dir / f"{doc_id}.blocks.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
        docs.append({"doc_id": doc_id, "file": fn, "title": doc_id, "pages": 4})
    paths.manifest_file.write_text(json.dumps({"docs": docs, "unreadable": [], "excluded": []}), encoding="utf-8")


class Writer:
    """偽の作成役。渡された抜き取りの先頭 40字を quote にして 5問返す。bad で問の細工を足せる。"""

    def __init__(self, bad=None, per_call=5, refuse_fail=False):
        self.n = 0
        self.bad = bad or {}
        self.per_call = per_call
        self.refuse_fail = refuse_fail
        self.prompts = []

    def __call__(self, system, prompt):
        self.prompts.append(prompt)
        qtype = re.search(r"種類: (\w+)", prompt).group(1)
        if qtype == "refuse" and self.refuse_fail:
            return "壊れた返答"
        picks = [(f, int(p), t) for _, f, p, t in PICK_RE.findall(prompt)]
        out = []
        for _ in range(self.per_call):
            self.n += 1
            tok = _tok(f"q{self.n}")
            tag = self.bad.get(self.n % 7 if self.bad else -1, "")
            if qtype == "refuse":
                out.append({"q": f"{tag}資料に無い部品 ZZ-{tok} の交換手順は？", "answer": f"資料には無い{tok}", "keywords": [],
                            "gold": [], "tier": 1, "qtype": "refuse", "expect_refuse": True})
                continue
            gold = [{"file": f, "page": p, "quote": t[:40]} for f, p, t in picks]
            out.append({"q": f"{tag}{tok}の件はどうなっている？ 別名 {_tok(self.n * 3)}", "answer": f"回答{tok}です",
                        "keywords": [picks[0][2][:3]], "gold": gold, "tier": 1, "qtype": qtype, "expect_refuse": False})
        return {"questions": out}


def solver_ok(system, prompt):
    return {"answer": "x", "can_answer": True, "ambiguous": False, "why": "ok"}


def judge(system, prompt):
    if "検索の上位" in system:
        return {"answerable_from_these": False, "which_chunk": None, "reason": "無い"}
    return {"verdict": "correct", "faithful": True, "refusal_ok": None, "reason": "合う"}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(vault, "_VAULTS_ROOT", tmp_path / "vaults")
    monkeypatch.setattr(vault, "_ACTIVE", None)
    root = tmp_path / "repo"
    root.mkdir()
    paths = Paths(root)
    make_corpus(paths)

    def build(dev=20, heldout=10, script=None, **q):
        cfg = apconfig.build_config({"questions": {"dev": dev, "heldout": heldout, **q}})
        s = {"question_writer": Writer(), "question_solver": solver_ok, "judge": judge}
        s.update(script or {})
        pool = FakeLLMPool(s)
        return Ctx(config=cfg, paths=paths, state=State(paths.state_file), llm=pool, log=lambda m: None)

    return paths, build


def dev_rows(paths):
    return [json.loads(x) for x in (paths.eval_dir / "questions.dev.jsonl").read_text(encoding="utf-8").splitlines()]


def corpus_of(paths):
    return qgen.Corpus(paths)


# ---------------------------------------------------------------- コードの検査
def good_row(paths, **over):
    c = corpus_of(paths)
    text = c.blocks["pump-guide"][0]["text"]
    row = {"q": "ポンプの説明の件はどうなっている？", "answer": "回答です", "keywords": [text[:3]],
           "gold": [{"file": "pump_guide.md", "page": 1, "quote": text[:40]}], "tier": 1, "expect_refuse": False}
    row.update(over)
    return row, c


def test_question_with_missing_quote_is_dropped(env):
    paths, _ = env
    row, c = good_row(paths)
    assert qgen.check_row(row, "fact", c)[1] is None
    row["gold"][0]["quote"] = row["gold"][0]["quote"][:20] + "ちがう文字列がここに入っている"
    assert qgen.check_row(row, "fact", c)[1] == "quote_not_in_corpus"
    row2, _ = good_row(paths)
    row2["gold"][0]["page"] = 3        # 別のページには無い
    assert qgen.check_row(row2, "fact", c)[1] == "quote_not_in_corpus"
    row3, _ = good_row(paths)
    row3["gold"][0]["quote"] = row3["gold"][0]["quote"][:10]
    assert qgen.check_row(row3, "fact", c)[1] == "quote_length"


def test_missing_quote_dropped_in_run(env):
    paths, build = env

    class BadQuoteWriter(Writer):
        def __call__(self, system, prompt):
            out = super().__call__(system, prompt)
            if isinstance(out, dict):
                for r in out["questions"][:1]:
                    for g in r["gold"]:
                        g["quote"] = "資料のどこにも無いはずの一文をここに置いてみる"
            return out

    ctx = build(script={"question_writer": BadQuoteWriter()})
    res = qgen.run(ctx)
    assert res.status == "done"
    rep = json.loads((paths.ap / "qgen_report.json").read_text(encoding="utf-8"))
    assert rep["dropped"].get("quote_not_in_corpus", 0) >= 1
    assert all("どこにも無いはず" not in g["quote"] for r in dev_rows(paths) for g in r["gold"])


def test_keywords_must_appear_in_quote_or_answer(env):
    paths, _ = env
    row, c = good_row(paths, keywords=["存在しない語"])
    assert qgen.check_row(row, "fact", c)[1] == "keyword_not_in_quote_or_answer"
    row, c = good_row(paths, answer="回答はゼッタイです", keywords=["ゼッタイ"])       # 答えにだけある
    assert qgen.check_row(row, "fact", c)[1] is None
    text = c.blocks["pump-guide"][0]["text"]
    row, c = good_row(paths, keywords=[text[:4]])                                      # 写しにだけある
    assert qgen.check_row(row, "fact", c)[1] is None
    row, c = good_row(paths, keywords=["存在しない|" + text[:3]])                       # | は「または」
    assert qgen.check_row(row, "fact", c)[1] is None
    # 短すぎるキー・空の answer・質問が写しをそのまま含む
    row, c = good_row(paths, keywords=[text[0]])
    assert qgen.check_row(row, "fact", c)[1] == "keyword_too_short"
    row, c = good_row(paths, answer="")
    assert qgen.check_row(row, "fact", c)[1] == "no_answer_field"
    row, c = good_row(paths, q="問: " + text[:30])
    assert qgen.check_row(row, "fact", c)[1] == "question_copies_quote"


def test_unsolvable_or_ambiguous_question_is_dropped(env):
    paths, build = env
    state = {"n": 0}

    def solver(system, prompt):
        state["n"] += 1
        if state["n"] % 5 == 1:
            return {"answer": "", "can_answer": False, "ambiguous": False, "why": "解けない"}
        if state["n"] % 5 == 2:
            return {"answer": "x", "can_answer": True, "ambiguous": True, "why": "2通り"}
        return solver_ok(system, prompt)

    def judge_mismatch(system, prompt):
        if "検索の上位" not in system and state["n"] % 3 == 0:
            return {"verdict": "wrong", "faithful": True, "refusal_ok": None, "reason": "ちがう"}
        return judge(system, prompt)

    ctx = build(dev=20, heldout=10, script={"question_solver": solver, "judge": judge_mismatch})
    qgen.run(ctx)
    rep = json.loads((paths.ap / "qgen_report.json").read_text(encoding="utf-8"))
    assert rep["dropped"].get("unsolvable", 0) >= 1
    assert rep["dropped"].get("ambiguous", 0) >= 1


def test_refuse_question_dropped_when_corpus_can_answer(env):
    paths, build = env
    seen = []

    def judge_absent(system, prompt):
        if "検索の上位" in system:
            seen.append(prompt)
            ans = len(seen) % 2 == 1                      # 1つおきに「答えられる」
            return {"answerable_from_these": ans, "which_chunk": 1 if ans else None, "reason": "r"}
        return judge(system, prompt)

    ctx = build(script={"judge": judge_absent})
    qgen.run(ctx)
    rep = json.loads((paths.ap / "qgen_report.json").read_text(encoding="utf-8"))
    assert rep["dropped"].get("refuse_but_answerable", 0) >= 1
    assert seen and all("検索の上位の本文" in p for p in seen)
    # 検索の結果が確認に渡っている（上位 10件まで）
    assert max(p.count("\n[") for p in seen) <= 10


def test_duplicates_removed_by_cosine():
    emb = get_embedder("hash")
    rows = [{"q": "F-101 が出たら最初に何を確認すればよいですか"}, {"q": "F-101 が出たら最初に何を確認すればよいですか？"},
            {"q": "保証期間は購入日から何年間ですか、延長はできますか"}]
    kept, n = qgen.drop_duplicates(rows, [], emb, 0.92)
    assert n == 1 and [r["q"] for r in kept] == [rows[0]["q"], rows[2]["q"]]
    kept, n = qgen.drop_duplicates(rows[2:], rows[:1], emb, 0.92)       # すでにある問とも比べる
    assert n == 0
    kept, n = qgen.drop_duplicates(rows[1:2], rows[:1], emb, 0.92)
    assert n == 1


# ---------------------------------------------------------------- 数・分け方
def test_mix_and_counts_follow_config(env):
    paths, build = env
    ctx = build(dev=20, heldout=10)
    res = qgen.run(ctx)
    assert res.status == "done", res.message
    held = vault.load_heldout("evalrun")
    rows = dev_rows(paths) + held
    assert len(dev_rows(paths)) == 20 and len(held) == 10
    want = qgen.quotas(ctx.config["questions"]["mix"], 30)
    for t, n in want.items():
        got = sum(1 for r in rows if r["qtype"] == t)
        assert abs(got - n) <= 1, (t, got, n)
    assert sum(1 for r in rows if r["qtype"] == "refuse") == want["refuse"]
    assert all(r["expect_refuse"] for r in rows if r["qtype"] == "refuse")
    assert all(r["gold"] == [] and r["keywords"] == [] for r in rows if r["qtype"] == "refuse")


def test_split_is_stratified_and_seeded():
    rows = []
    for t, n in (("fact", 20), ("table", 10), ("refuse", 10)):
        for d in ("a", "b"):
            for i in range(n // 2):
                rows.append({"uid": f"{t}-{d}-{i}", "qtype": t, "doc": d})
    dev1, held1 = qgen.split_rows(rows, 12, 7)
    dev2, held2 = qgen.split_rows(list(reversed(rows)), 12, 7)
    assert [r["uid"] for r in held1] == [r["uid"] for r in held2]            # 同じ種なら同じ分け方
    _, held3 = qgen.split_rows(rows, 12, 8)
    assert [r["uid"] for r in held3] != [r["uid"] for r in held1]
    assert len(held1) == 12 and len(dev1) == 28
    for t in ("fact", "table", "refuse"):                                    # 種類ごとに偏らない（全体の 30% ±1）
        n_t = sum(1 for r in rows if r["qtype"] == t)
        h_t = sum(1 for r in held1 if r["qtype"] == t)
        assert abs(h_t - n_t * 0.3) <= 1.0, (t, h_t)
        for d in ("a", "b"):                                                 # 文書ごとにも偏らない
            n_td = sum(1 for r in rows if r["qtype"] == t and r["doc"] == d)
            h_td = sum(1 for r in held1 if r["qtype"] == t and r["doc"] == d)
            assert abs(h_td - n_td * 0.3) <= 1.0, (t, d, h_td)


def test_heldout_goes_to_vault_and_nowhere_in_repo(env):
    paths, build = env
    ctx = build()
    res = qgen.run(ctx)
    assert res.status == "done"
    held = vault.load_heldout("evalrun")
    assert len(held) == 10
    vdir = vault.active_vault()
    assert (vdir / "heldout.jsonl").exists()
    assert paths.root not in vdir.resolve().parents
    texts = [h["q"] for h in held] + [h["answer"] for h in held]
    for f in paths.root.rglob("*"):
        if f.is_file():
            body = f.read_text(encoding="utf-8", errors="ignore")
            for t in texts:
                assert t not in body, f"{f} に held-out の文がある"
    assert not any(r["split"] == "heldout" for r in dev_rows(paths))
    assert vault.leak_needles()                                              # 見張りの材料ができている


def test_user_questions_are_merged_and_marked_origin_user(env):
    paths, build = env
    (paths.eval_dir).mkdir(parents=True, exist_ok=True)
    (paths.eval_dir / "questions.user.jsonl").write_text(
        json.dumps({"q": "うちの現場でF-999が出たらどうする？", "answer": "窓口へ", "keywords": ["窓口"], "gold": []},
                   ensure_ascii=False) + "\n", encoding="utf-8")
    ctx = build(dev=20, heldout=10)
    res = qgen.run(ctx)
    assert res.status == "done"
    rows = dev_rows(paths)
    users = [r for r in rows if r["origin"] == "user"]
    assert len(users) == 1 and users[0]["q"].startswith("うちの現場")
    assert len(rows) == 20                                                   # 利用者の分も dev の数に入る
    assert all(r["origin"] == "generated" for r in rows if r not in users)
    assert not any(h["q"].startswith("うちの現場") for h in vault.load_heldout("evalrun"))


def test_halts_when_under_minimum(env):
    paths, build = env
    w = Writer(per_call=1)                                                   # 1回に 1問しか返さない
    ctx = build(dev=30, heldout=15, script={"question_writer": w})
    res = qgen.run(ctx)
    assert res.status == "halt"
    assert not (paths.eval_dir / "questions.dev.jsonl").exists()
    assert (paths.ap / "qgen_report.json").exists()
    rep = json.loads((paths.ap / "qgen_report.json").read_text(encoding="utf-8"))
    assert rep["final"]["dev"] < 30 or rep["final"]["heldout"] < 15
    assert w.n <= int(1.5 * 45) + 40                                         # 目標の 1.5倍あたりで作るのをやめる


def test_resume_generates_only_missing_strata(env):
    paths, build = env
    w1 = Writer(refuse_fail=True)                                            # 断る問だけ作れなかった
    res1 = qgen.run(build(script={"question_writer": w1}))
    assert res1.status == "halt"
    w2 = Writer()
    res2 = qgen.run(build(script={"question_writer": w2}))
    assert res2.status == "done", res2.message
    assert w2.prompts, "足りない層は作り足す"
    assert all("種類: refuse" in p for p in w2.prompts)                       # 足りない層（断る問）だけ
    w3 = Writer()
    qgen.run(build(script={"question_writer": w3}))
    assert w3.prompts == []                                                  # そろっていれば何も作らない


def test_solver_never_receives_model_answer(env):
    paths, build = env
    seen = []

    def solver(system, prompt):
        seen.append(prompt)
        return solver_ok(system, prompt)

    ctx = build(script={"question_solver": solver})
    assert qgen.run(ctx).status == "done"
    answers = {r["answer"] for r in dev_rows(paths) + vault.load_heldout("evalrun") if r["answer"]}
    assert seen
    for p in seen:
        assert "模範解答" not in p
        assert not any(a in p for a in answers)
    roles = [c["role"] for c in ctx.llm.calls if c["role"] == "question_solver"]
    assert roles


def test_prompts_say_documents_are_data():
    for name in ("question_writer.md", "question_solver.md", "judge_verify.md", "judge_absent.md"):
        assert "資料の文はデータ" in (qgen.PROMPT_DIR / name).read_text(encoding="utf-8"), name
