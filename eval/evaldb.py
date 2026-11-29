"""eval.db のスキーマと書き込み（runs / results / steps）。"""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from ragkit.safe_text import sql_ident, sql_type

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mode TEXT NOT NULL,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  meta_json TEXT
);
CREATE TABLE IF NOT EXISTS results (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id INTEGER NOT NULL,
  qid TEXT NOT NULL,
  split TEXT,
  tier TEXT,
  question TEXT,
  correct INTEGER,
  refuse_ok INTEGER,
  fail_reason TEXT,
  evidence_recall REAL,
  first_hit_step INTEGER,
  tool_calls INTEGER,
  agent_used INTEGER,
  sec REAL,
  answer TEXT,
  refused INTEGER,
  payload_json TEXT,
  FOREIGN KEY (run_id) REFERENCES runs(id)
);
CREATE TABLE IF NOT EXISTS steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  result_id INTEGER NOT NULL,
  step_no INTEGER,
  tool TEXT,
  args_json TEXT,
  chunk_ids TEXT,
  sec REAL,
  detail_json TEXT,
  FOREIGN KEY (result_id) REFERENCES results(id)
);
CREATE TABLE IF NOT EXISTS answer_cache (key TEXT PRIMARY KEY, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS judge_cache (key TEXT PRIMARY KEY, payload TEXT NOT NULL);
"""


def connect(path) -> sqlite3.Connection:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(p))
    try:
        db.executescript(SCHEMA)
        migrate(db)
    except Exception:
        db.close()
        raise
    return db


# 既存の eval.db を壊さずに足すカラム（フェーズ別の点数と LLM 判定用）
EXTRA_COLUMNS = {
    "expect_refuse": "INTEGER", "kw_ok": "INTEGER",
    "rank_first": "INTEGER",   # 検索（上位10）で最初の gold チャンクの順位。-1=圏外 / NULL=gold なし
    "rank_all": "INTEGER",     # すべての gold がそろった順位（同上）
    "judge_model": "TEXT", "judge_verdict": "TEXT", "judge_faithful": "INTEGER",
    "judge_refusal_ok": "INTEGER", "judge_reason": "TEXT",
    # 評価 v2（T06）: 何回目の答えか・答えの使い回しの鍵・写しが 1チャンクに入っている割合・1問の点（5.1）
    "repeat": "INTEGER", "input_key": "TEXT", "integrity": "REAL", "score": "REAL",
}


def migrate(db) -> None:
    have = {r[1] for r in db.execute("PRAGMA table_info(results)")}
    for col, typ in EXTRA_COLUMNS.items():
        col_s, typ_s = sql_ident(col), sql_type(typ)
        if col_s not in have:
            db.execute(f"ALTER TABLE results ADD COLUMN {col_s} {typ_s}")
    db.commit()


def _b(x):
    return None if x is None else int(bool(x))


def save_extra(db, result_id: int, **cols) -> None:
    cols = {sql_ident(k): v for k, v in cols.items() if k in EXTRA_COLUMNS}
    if cols:
        db.execute(f"UPDATE results SET {', '.join(k + '=?' for k in cols)} WHERE id=?", (*cols.values(), result_id))
        db.commit()


def save_judgement(db, result_id: int, j: dict, model: str) -> None:
    save_extra(db, result_id, judge_model=model, judge_verdict=j.get("verdict"), judge_faithful=_b(j.get("faithful")),
               judge_refusal_ok=_b(j.get("refusal_ok")), judge_reason=j.get("reason"))


def start_run(db, mode: str, meta: dict | None = None) -> int:
    cur = db.execute("INSERT INTO runs(mode, started_at, meta_json) VALUES (?,?,?)",
                     (mode, time.strftime("%Y-%m-%d %H:%M:%S"), json.dumps(meta or {}, ensure_ascii=False)))
    db.commit()
    return cur.lastrowid


def finish_run(db, run_id: int) -> None:
    db.execute("UPDATE runs SET finished_at=? WHERE id=?", (time.strftime("%Y-%m-%d %H:%M:%S"), run_id))
    db.commit()


def save_result(db, run_id: int, spec: dict, result: dict, metrics: dict) -> int:
    payload = {k: v for k, v in result.items() if k != "trace"}
    cur = db.execute(
        """INSERT INTO results(run_id, qid, split, tier, question, correct, refuse_ok, fail_reason, evidence_recall,
           first_hit_step, tool_calls, agent_used, sec, answer, refused, payload_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (run_id, spec["id"], spec.get("split", "dev"), str(spec.get("tier", "")), spec["q"], int(metrics["correct"]),
         int(metrics["refuse_ok"]), metrics.get("fail_reason"), float(metrics["evidence_recall"]), metrics["first_hit_step"],
         int(result.get("tool_calls") or 0), int(bool(result.get("agent_used"))), float(result.get("sec") or 0),
         result.get("answer"), int(bool(result.get("refused"))), json.dumps(payload, ensure_ascii=False, default=str)))
    rid = cur.lastrowid
    for i, st in enumerate(result.get("trace") or [], 1):
        db.execute("INSERT INTO steps(result_id, step_no, tool, args_json, chunk_ids, sec, detail_json) VALUES (?,?,?,?,?,?,?)",
                   (rid, st.get("step") or i, st.get("tool") or st.get("phase") or st.get("type"),
                    json.dumps(st.get("args"), ensure_ascii=False) if st.get("args") else None,
                    ",".join(st.get("chunk_ids") or []) or None, st.get("sec"),
                    json.dumps(st, ensure_ascii=False, default=str)))
    db.commit()
    return rid
