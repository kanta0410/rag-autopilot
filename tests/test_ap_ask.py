"""T12: `ap ask` の合格のテスト。LLM は偽物（FakeLLM を FakeLLMPool の answerer 役に入れる）。claude は呼ばない。"""
import json
import shutil
from pathlib import Path

import pytest
import yaml

from autopilot import ask
from autopilot.config import build_config
from autopilot.llm_pool import FakeLLMPool
from autopilot.paths import Paths
from autopilot.stages import Ctx

QUESTION = "F-101 が出たら最初に何を確認する？"


def make_ctx(tmp_path, fake_llm, config=None, db_src=None, runtime=None):
    root = tmp_path / "repo"
    (root / "data").mkdir(parents=True)
    if db_src is not None:
        shutil.copy(db_src, root / "data" / "rag.db")
    if runtime is not None:
        (root / "domain").mkdir(parents=True, exist_ok=True)
        (root / "domain" / "runtime.yaml").write_text(yaml.safe_dump(runtime), encoding="utf-8")
    pool = FakeLLMPool({"answerer": fake_llm()})
    cfg = build_config(config)
    return Ctx(config=cfg, paths=Paths(root), state=None, llm=pool, log=lambda m: None), pool


def test_ask_uses_mode_from_runtime_yaml(tmp_path, fake_llm, db_path, capsys):
    ctx, pool = make_ctx(tmp_path, fake_llm, db_src=db_path, runtime={"mode": "normal", "answer_model": "haiku"})
    assert ask.main(ctx, ["--full", QUESTION]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["mode"] == "normal"
    assert out["agent_used"] is False                       # normal は通常 RAG だけ（エージェントを使わない）
    assert pool.calls and pool.calls[0]["role"] == "answerer"


def test_ask_prints_answer_and_citations(tmp_path, fake_llm, db_path, capsys):
    ctx, _ = make_ctx(tmp_path, fake_llm, db_src=db_path)
    assert ask.main(ctx, [QUESTION]) == 0
    out = capsys.readouterr().out
    assert "答えです" in out
    assert "出典:" in out and " p." in out


def test_question_log_off_by_default_and_on_when_enabled(tmp_path, fake_llm, db_path, capsys):
    ctx, _ = make_ctx(tmp_path, fake_llm, db_src=db_path)
    assert ask.main(ctx, [QUESTION]) == 0
    log = Path(ctx.paths.ap) / "logs" / "questions.jsonl"
    assert not log.exists()                                  # 既定では残さない

    ctx2, _ = make_ctx(tmp_path / "on", fake_llm, config={"runtime": {"log_questions": True}}, db_src=db_path)
    assert ask.main(ctx2, [QUESTION]) == 0
    log2 = Path(ctx2.paths.ap) / "logs" / "questions.jsonl"
    rows = [json.loads(x) for x in log2.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1 and rows[0]["question"] == QUESTION


def test_ask_refuses_before_ingest_with_clear_message(tmp_path, fake_llm, capsys):
    ctx, pool = make_ctx(tmp_path, fake_llm)                 # data/rag.db が無い
    assert ask.main(ctx, [QUESTION]) == ask.EXIT_BLOCKED == 2
    err = capsys.readouterr().err
    assert "取り込" in err and "ap quickstart" in err
    assert pool.calls == []                                  # LLM は1回も呼んでいない
