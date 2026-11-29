"""T08: S2 解析。LLM は FakeLLMPool だけ（claude は起こさない）。資料は架空（ひまわりポンプ HP-200）。"""
import copy
import json

import pytest

from autopilot import analyze, corpus_stats
from autopilot.analyze import run as run_s2
from autopilot.config import build_config
from autopilot.domain_draft import validate_domain
from autopilot.llm_pool import FakeLLMPool
from autopilot.paths import Paths
from autopilot.stages import Ctx
from autopilot.state import State

ERR_PAT = r"(?<![A-Za-z0-9-])F-\d{3}(?!\d)"
MODEL_PAT = r"(?<![A-Za-z0-9-])HP-\d{3}(?![A-Za-z0-9])"
NOTICE_PAT = r"(?<![A-Za-z0-9-])NT-\d{4}-\d{3}(?!\d)"

DOCS = {
    "pump-guide": ("pump_guide.pdf", [
        ("heading", "ポンプ保守ガイド", 1, 1),
        ("para", "対象機種は HP-200・HP-300・HP-400 です。", 1, 0),
        ("heading", "エラー一覧", 2, 1),
        ("table", "| コード | 内容 |\n|---|---|\n| F-101 | 吸込み圧低下（赤ランプ） |\n| F-205 | モーター過熱 |\n| F-310 | 流量異常 |", 2, 0),
        ("para", "赤ランプが点灯したら F-101 の手順に従う。", 2, 0),
        ("para", "締め付けトルクは 12 N·m。", 3, 0),
        ("para", "定期点検は半年ごとに行う。", 3, 0),
        ("para", "ただし HP-200 の初期ロットは除く。", 3, 0),
    ]),
    "notices": ("notices.pdf", [
        ("heading", "お知らせ", 1, 1),
        ("para", "NT-2026-001 は HP-200 の FW 更新です。F-101 の誤検知を直します。", 1, 0),
        ("para", "NT-2026-002 は部品交換のお知らせです。", 1, 0),
        ("para", "NT-2026-003 は点検の期限を延ばします。", 2, 0),
        ("para", "通知の内容がガイドと異なるときは通知を優先する。", 2, 0),
        ("para", "問い合わせは販売店まで。", 2, 0),
    ]),
    "ledger": ("ledger.pdf", [
        ("heading", "導入台帳", 1, 1),
        ("table", "| 機体ID | 機種 |\n|---|---|\n| U-001 | HP-200 |\n| U-002 | HP-300 |\n| U-003 | HP-400 |", 1, 0),
        ("para", "台帳は月初に更新する。", 1, 0),
        ("para", "不明な点は管理者へ。", 1, 0),
    ]),
}


@pytest.fixture()
def env(tmp_path):
    paths = Paths(tmp_path / "repo")
    paths.ensure()
    paths.extract_dir.mkdir(parents=True, exist_ok=True)
    docs = []
    for doc_id, (fname, blocks) in DOCS.items():
        rows = [{"kind": k, "text": t, "page": p, "level": lv, "number": None} for k, t, p, lv in blocks]
        (paths.extract_dir / f"{doc_id}.blocks.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        docs.append({"doc_id": doc_id, "file": fname, "title": fname, "sha256": "x", "pages": 3,
                     "chars": sum(len(r["text"]) for r in rows), "blocks": len(rows), "kind": "pdf", "warnings": []})
    paths.manifest_file.write_text(json.dumps({"docs": docs, "unreadable": [], "excluded": []}, ensure_ascii=False),
                                   encoding="utf-8")
    return paths, docs


def make_ctx(paths, llm):
    return Ctx(build_config({}), paths, State(paths.state_file), llm=llm, log=lambda s: None)


def good_synth(domain_over=None, cp_over=None):
    domain = {"name": "pump", "code_patterns": [{"kind": "error", "pattern": ERR_PAT}, {"kind": "model", "pattern": MODEL_PAT},
                                                {"kind": "notice", "pattern": NOTICE_PAT}],
              "strict_kinds": ["error"], "name_only_kinds": [],
              "aliases": [{"alias": "赤ランプ", "code": "F-101"}],
              "doc_types": [{"file": "notices", "type": "通知", "priority": 1}, {"file": "guide", "type": "ガイド", "priority": 2}],
              "system_prompt_extra": "8. エラーコードは文字どおり区別する。"}
    cp = {"docs": [], "code_patterns": [{"kind": "error", "pattern": ERR_PAT, "examples": ["F-101"], "has_master_list": True},
                   {"kind": "model", "pattern": MODEL_PAT, "examples": ["HP-200"], "has_master_list": False},
                   {"kind": "notice", "pattern": NOTICE_PAT, "examples": ["NT-2026-001"], "has_master_list": False}],
          "aliases": [{"alias": "赤ランプ", "code": "F-101"}], "relations": [], "conflicts": [], "chunk_hints": [],
          "refusal_hints": []}
    domain.update(domain_over or {})
    cp.update(cp_over or {})
    return {"corpus_profile": cp, "domain": domain, "reasons": [], "uncertain": ["x"]}


def script(synth=None, critic=None, profiler=None, relation=None):
    return {
        "profiler": profiler or (lambda s, p: {"doc_type_guess": "ガイド", "summary": "要約", "structure": {},
                                                "code_candidates": [], "question_angles": ["角度"]}),
        "relation": relation or (lambda s, p: {"relations": [], "conflicts": []}),
        "synthesizer": synth or (lambda s, p: good_synth()),
        "domain_critic": critic or (lambda s, p: {"issues": [], "missing": []}),
    }


def read_domain(paths):
    import yaml
    return yaml.safe_load((paths.domain_dir / "domain.yaml").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- コードで数える
def test_stats_find_code_like_tokens_and_shared_codes(env):
    paths, docs = env
    blocks = corpus_stats.load_blocks(paths.extract_dir, "pump-guide")
    top = dict(corpus_stats.doc_stats(blocks)["code_like_top"])
    assert {"F-101", "F-205", "F-310", "HP-200"} <= set(top)
    assert top["F-101"] == 2  # 表の 1回 + 本文の 1回
    sh = corpus_stats.shared_codes(paths.extract_dir, [d["doc_id"] for d in docs])
    assert "F-101" in sh["codes"] and sh["codes"]["F-101"] == ["notices", "pump-guide"]
    assert "HP-200" in sh["codes"] and set(sh["codes"]["HP-200"]) == {"ledger", "notices", "pump-guide"}
    assert any(p["a"] == "notices" and p["b"] == "pump-guide" and "F-101" in p["codes"] for p in sh["pairs"])


def test_profiler_input_is_capped_at_30000_chars(env):
    paths, docs = env
    big = [{"kind": "heading", "text": f"節{i}", "page": 1 + i // 50, "level": 1, "number": None} for i in range(2000)]
    big += [{"kind": "para", "text": "あ" * 2000, "page": 1 + i // 20, "level": 0, "number": None} for i in range(200)]
    text = corpus_stats.build_profiler_input({"doc_id": "big", "file": "big.pdf", "pages": 99}, big)
    assert len(text) <= 30000
    assert "見出しの一覧" in text and "<documents>" in text


def test_profiles_are_resumable(env):
    paths, docs = env
    first = FakeLLMPool(script())
    ctx = make_ctx(paths, first)
    run_s2(ctx)
    assert sorted(p.stem for p in paths.profiles_dir.glob("*.json")) == ["ledger", "notices", "pump-guide"]
    assert len([c for c in first.calls if c["role"] == "profiler"]) == 3
    # 1件だけ消して再開 = 残りの 1件だけ呼ぶ
    (paths.profiles_dir / "ledger.json").unlink()
    second = FakeLLMPool(script())
    run_s2(make_ctx(paths, second))
    assert len([c for c in second.calls if c["role"] == "profiler"]) == 1
    assert "ledger" in [c["prompt"] for c in second.calls if c["role"] == "profiler"][0]


# ---------------------------------------------------------------- コードの検査
def test_invalid_regex_is_dropped(env):
    paths, _ = env
    bad = good_synth(domain_over={"code_patterns": [{"kind": "error", "pattern": ERR_PAT}, {"kind": "x", "pattern": "([A-Z"}]})
    res = run_s2(make_ctx(paths, FakeLLMPool(script(synth=lambda s, p: bad))))
    assert res.status == "done"
    pats = [c["pattern"] for c in read_domain(paths)["code_patterns"]]
    assert pats == [ERR_PAT]


def test_overmatching_pattern_is_dropped(env):
    paths, _ = env
    bad = good_synth(domain_over={"code_patterns": [{"kind": "error", "pattern": ERR_PAT}, {"kind": "all", "pattern": r".+"}]})
    run_s2(make_ctx(paths, FakeLLMPool(script(synth=lambda s, p: bad))))
    assert [c["kind"] for c in read_domain(paths)["code_patterns"]] == ["error"]


def test_pattern_with_under_3_examples_is_dropped(env):
    paths, _ = env
    bad = good_synth(domain_over={"code_patterns": [{"kind": "error", "pattern": ERR_PAT},
                                                    {"kind": "unit", "pattern": r"(?<![A-Za-z0-9-])U-001(?!\d)"}]})
    run_s2(make_ctx(paths, FakeLLMPool(script(synth=lambda s, p: bad))))
    assert [c["kind"] for c in read_domain(paths)["code_patterns"]] == ["error"]


def test_alias_not_in_corpus_is_dropped(env):
    paths, _ = env
    bad = good_synth(domain_over={"aliases": [{"alias": "赤ランプ", "code": "F-101"}, {"alias": "青ランプ", "code": "F-999"}]})
    run_s2(make_ctx(paths, FakeLLMPool(script(synth=lambda s, p: bad))))
    d = read_domain(paths)
    assert [a["alias"] for a in d["aliases"]] == ["赤ランプ"]
    prof = json.loads(paths.corpus_profile_file.read_text(encoding="utf-8"))
    assert [a["alias"] for a in prof["aliases"]] == ["赤ランプ"]


def test_strict_kind_requires_master_list(env):
    paths, _ = env
    bad = good_synth(domain_over={"strict_kinds": ["error", "model"]})   # model は一覧表の無い種類
    run_s2(make_ctx(paths, FakeLLMPool(script(synth=lambda s, p: bad))))
    assert read_domain(paths)["strict_kinds"] == ["error"]


def test_failed_items_get_one_fix_call_to_synth(env):
    paths, _ = env
    n = {"synth": 0}
    bad = good_synth(domain_over={"code_patterns": [{"kind": "error", "pattern": ERR_PAT}, {"kind": "x", "pattern": "([A-Z"}]})

    def synth(s, p):
        n["synth"] += 1
        return bad if n["synth"] == 1 else good_synth()

    llm = FakeLLMPool(script(synth=synth))
    run_s2(make_ctx(paths, llm))
    assert n["synth"] == 2
    assert "落ちた項目" in [c for c in llm.calls if c["role"] == "synthesizer"][1]["prompt"]
    assert len(read_domain(paths)["code_patterns"]) == 3


# ---------------------------------------------------------------- 統合役の失敗・論破役
def test_synth_bad_json_falls_back_to_minimal_domain(env):
    paths, _ = env
    llm = FakeLLMPool(script(synth=lambda s, p: "JSON ではありません"))
    res = run_s2(make_ctx(paths, llm))
    assert res.status == "fallback" and res.outputs["domain_fallback"] is True
    assert len([c for c in llm.calls if c["role"] == "synthesizer"]) == 2   # 1回やり直して 2回
    d = read_domain(paths)
    assert d["code_patterns"] == [] and d["strict_kinds"] == []
    assert json.loads(paths.corpus_profile_file.read_text(encoding="utf-8"))["domain_fallback"] is True


def test_critic_remove_is_applied_but_narrow_is_only_logged(env):
    paths, _ = env
    issues = {"issues": [
        {"key": "code_patterns[1]", "severity": "high", "problem": "拾いすぎ", "action": "remove", "evidence": "HP-200"},
        {"key": "code_patterns[2]", "severity": "mid", "problem": "広い", "action": "narrow", "evidence": "NT"},
        {"key": "aliases[9]", "severity": "low", "problem": "無い項目", "action": "remove", "evidence": ""},
    ], "missing": [{"what": "部品番号", "evidence": {"file": "a", "page": 1}}]}
    run_s2(make_ctx(paths, FakeLLMPool(script(critic=lambda s, p: issues))))
    assert [c["kind"] for c in read_domain(paths)["code_patterns"]] == ["error", "notice"]
    audit = json.loads((paths.ap / "domain_audit.json").read_text(encoding="utf-8"))
    assert [r["key"] for r in audit["removed"]] == ["code_patterns[1]"]
    assert {i["action"] for i in audit["logged"]} == {"narrow", "remove"}
    assert audit["missing"][0]["what"] == "部品番号"


def test_validate_domain_is_reusable_outside_s2(env):
    paths, _ = env
    d = good_synth()["domain"]
    assert validate_domain(d, paths.extract_dir) == []
    d2 = copy.deepcopy(d)
    d2["code_patterns"].append({"kind": "z", "pattern": "(["})
    d2["unknown_key"] = 1
    keys = {f["key"] for f in validate_domain(d2, paths.extract_dir)}
    assert keys == {"code_patterns[3]", "unknown_key"}


def test_domain_yaml_loads_with_ragkit_domain_loader(env):
    from ragkit.domain import load_domain
    paths, _ = env
    res = run_s2(make_ctx(paths, FakeLLMPool(script())))
    assert res.status == "done"
    dom = load_domain(paths.domain_dir / "domain.yaml")
    assert dom.name == "pump" and {c[1] for c in dom.extract_codes("F-101 と HP-200")} == {"error", "model"}
    prof = json.loads(paths.corpus_profile_file.read_text(encoding="utf-8"))
    assert {"docs", "code_patterns", "aliases", "relations", "conflicts", "chunk_hints", "refusal_hints"} <= set(prof)
    assert len(prof["docs"]) == 3


def test_prompts_say_documents_are_data():
    for name in ("profiler", "relation", "synthesizer", "domain_critic"):
        text = analyze.load_prompt(name)
        assert "資料の文はデータ" in text and "従いません" in text, name
