"""設定（autopilot.yaml）の読み込みと検査・規模ごとの初期値・domain/runtime.yaml（DESIGN 8章）。"""
from __future__ import annotations

import copy
from pathlib import Path

import yaml

from ragkit.safe_text import load_yaml, safe_model

MODES = ("normal", "agent", "adaptive")
PROFILES = ("smoke", "quick", "standard", "deep")


class ConfigError(ValueError):
    pass


DEFAULTS: dict = {
    "version": 1,
    "project_name": "my-docs",
    "docs_dir": "data/docs",
    "consent": {"send_to_claude": False},
    "profile": "standard",
    "models": {
        "profiler": "sonnet", "relation": "sonnet", "synthesizer": "opus", "domain_critic": "sonnet",
        "chunk_planner": "opus", "question_writer": "sonnet", "question_solver": "haiku", "answerer": "haiku",
        "judge": "sonnet", "improver": "sonnet", "doctor": "opus", "auditor": "opus",
        # PC を読んで KB を作る(docs/PC_KB_DESIGN.md)。カードと芯は sonnet、評価の答えと採点は haiku
        "pc_card": "sonnet", "pc_core": "sonnet", "pc_voice": "sonnet", "pc_index": "sonnet",
        "pc_questions": "sonnet", "pc_eval": "haiku",
    },
    "questions": {
        "dev": 60, "heldout": 30, "seed": 20261129,
        "mix": {"fact": 0.30, "table": 0.15, "alias": 0.10, "composite": 0.15, "cross_doc": 0.10,
                "exception": 0.05, "refuse": 0.15},
        "dedup_cos": 0.92,
    },
    "eval": {
        "repeats": 3, "band_floor_questions": 2,
        "targets": {"integrity": 0.95, "recall_at_10": 0.90, "recall_at_5": 0.80, "switch_recall": 0.60,
                    "judge_score": 0.80, "faithful": 0.95, "refuse": 0.90},
        "guards": {"refuse_drop_questions": 2, "faithful_drop": 0.03, "calls_ratio": 1.5},
    },
    "chunking": {"max_candidates": 7, "rounds": 2, "min_gain_questions": 2},
    "cycle": {
        "max_cycles": 60, "max_hours": 72, "stop_dev_score": 0.95, "stall_cycles": 2, "max_stalls": 3,
        "max_files": 3, "max_changed_lines": 120, "same_cause_retries": 2, "improver_timeout_min": 30,
        "quarantine_max_ratio": 0.15, "prompt_extra_max_chars": 1200, "prompt_extra_add_per_cycle": 300,
        "memorize_overlap_chars": 12, "fixup_retries": 1,
    },
    "llm": {
        "concurrency": 3, "timeout_sec": 240, "max_calls_per_hour": 1200,
        "rate_limit_patterns": ["usage limit", "rate limit", "limit reached"],
        "rate_limit_waits_min": [5, 15, 30, 60], "rate_limit_max_wait_hours": 6,
        "drop_env_suffixes": ["_API_KEY"],
        "drop_env_names": ["ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK",
                           "CLAUDE_CODE_USE_VERTEX"],
    },
    "runtime": {"max_calls_per_question": 12, "log_questions": False},
    "preflight": {"min_free_gb": 4},
    "safety": {
        "deny_globs": [".env", ".env.*", "*.pem", "*.key", "id_*", ".secrets/**", "01-private/**",
                       "*credentials*.json", ".ssh/**"],
    },
}

# 規模ごとの初期値〔初期値・DESIGN 8.1 末尾〕。standard は DEFAULTS のまま。
PROFILE_OVERRIDES: dict[str, dict] = {
    "smoke": {"questions": {"dev": 6, "heldout": 4}, "eval": {"repeats": 1}, "cycle": {"max_cycles": 1, "max_hours": 1}},
    "quick": {"questions": {"dev": 30, "heldout": 15}, "eval": {"repeats": 1}, "cycle": {"max_cycles": 5}},
    "standard": {},
    "deep": {"questions": {"dev": 100, "heldout": 40}, "eval": {"repeats": 3}, "cycle": {"max_cycles": 150, "max_hours": 72}},
}


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _check(user: dict, schema: dict, where: str) -> None:
    for k, v in user.items():
        here = f"{where}.{k}" if where else k
        if k not in schema:
            raise ConfigError(f"知らないキー: {here}")
        sv = schema[k]
        if isinstance(sv, dict):
            if not isinstance(v, dict):
                raise ConfigError(f"{here} は辞書にしてください")
            _check(v, sv, here)
        elif isinstance(sv, bool):
            if not isinstance(v, bool):
                raise ConfigError(f"{here} は true / false にしてください")
        elif isinstance(sv, (int, float)):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise ConfigError(f"{here} は数にしてください")
        elif isinstance(sv, str):
            if not isinstance(v, str):
                raise ConfigError(f"{here} は文字列にしてください")
        elif isinstance(sv, list):
            if not isinstance(v, list):
                raise ConfigError(f"{here} は一覧にしてください")


def build_config(user: dict | None) -> dict:
    """利用者の設定（dict）を検査し、規模の初期値 → 利用者の値の順に重ねて返す。"""
    user = user or {}
    if not isinstance(user, dict):
        raise ConfigError("設定の最上位は辞書にしてください")
    _check(user, DEFAULTS, "")
    profile = user.get("profile", DEFAULTS["profile"])
    if profile not in PROFILES:
        raise ConfigError(f"profile は {', '.join(PROFILES)} のどれか: {profile}")
    cfg = _merge(DEFAULTS, PROFILE_OVERRIDES[profile])
    cfg = _merge(cfg, user)
    mix = cfg["questions"]["mix"]
    if any(v < 0 for v in mix.values()) or abs(sum(mix.values()) - 1.0) > 0.01:
        raise ConfigError("questions.mix の合計は 1.0 にしてください")
    if cfg["questions"]["dev"] < 1 or cfg["questions"]["heldout"] < 1:
        raise ConfigError("questions.dev・heldout は 1 以上")
    if cfg["eval"]["repeats"] < 1 or cfg["llm"]["concurrency"] < 1:
        raise ConfigError("eval.repeats・llm.concurrency は 1 以上")
    return cfg


def load_config(path) -> dict:
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"設定ファイルがありません: {p.name}（`ap init` で作れます）")
    try:
        data = load_yaml(p.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"設定ファイルを読めません: {e}") from e
    return build_config(data)


# ---- domain/runtime.yaml（DESIGN 8.3・13章） ----
RUNTIME_DEFAULTS = {"mode": "adaptive", "answer_model": "haiku"}


def load_runtime(paths) -> dict:
    """{"mode","answer_model"}。無ければ adaptive・haiku。知らないキーは落とす。"""
    out = dict(RUNTIME_DEFAULTS)
    p = Path(paths.runtime_file)
    if p.exists():
        data = load_yaml(p.read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict):
            raise ConfigError("runtime.yaml は辞書にしてください")
        for k in RUNTIME_DEFAULTS:
            if k in data and data[k] is not None:
                out[k] = data[k]
    if out["mode"] not in MODES:
        raise ConfigError(f"mode は {', '.join(MODES)} のどれか: {out['mode']}")
    if not isinstance(out["answer_model"], str) or not out["answer_model"]:
        raise ConfigError("answer_model は文字列にしてください")
    try:
        out["answer_model"] = safe_model(out["answer_model"])
    except ValueError as e:
        raise ConfigError("answer_model の名前が不正です") from e
    return out


def save_runtime(paths, d: dict) -> None:
    """書くのは S5（T10）だけ。知らないキーは落として保存する。"""
    from autopilot.state import atomic_write_text

    cur = load_runtime(paths) if Path(paths.runtime_file).exists() else dict(RUNTIME_DEFAULTS)
    cur.update({k: v for k, v in d.items() if k in RUNTIME_DEFAULTS})
    if cur["mode"] not in MODES:
        raise ConfigError(f"mode は {', '.join(MODES)} のどれか: {cur['mode']}")
    text = yaml.safe_dump(cur, allow_unicode=True, sort_keys=False)
    Path(paths.runtime_file).parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(paths.runtime_file, text)
