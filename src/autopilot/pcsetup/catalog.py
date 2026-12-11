"""カタログの読み込み・検査・doctor の結果のまとめ。ネットにも PC の設定にも触れない。"""
from __future__ import annotations

import json
import re
from pathlib import Path

CATALOG_PATH = Path(__file__).with_name("catalog.json")
STAGE_ORDER = ("T0", "T1", "T2", "T3", "T4", "T5")
KINDS = ("tool", "account", "setting")
# スクリプトに実装がある名前だけ(カタログから任意のコマンドを動かさない)
PROBES = {"uv_python", "wsl_distro", "gh_auth", "claude_auth", "git_identity", "env_keys", "unknown_local"}
METHODS = {"winget", "uv_python", "claude_script", "npm_global", "uv_tool", "manual"}
DETECT_KEYS = {"commands", "paths", "files", "env", "appx", "probe"}
REQUIRED_FIELDS = ("id", "name", "kind", "stage", "required", "why", "free_tier", "minutes", "needs", "url", "stop_at", "detect")
_ENV_NAME = re.compile(r"^[A-Z][A-Z0-9_]{2,40}$")
_PKG = re.compile(r"^[A-Za-z0-9._\-\[\]]+$")
_SAFE_ARG = re.compile(r"^[A-Za-z0-9.\-]+$")


def load_catalog(path: Path | str | None = None) -> dict:
    return json.loads(Path(path or CATALOG_PATH).read_text(encoding="utf-8"))


def validate(cat: dict) -> list[str]:
    """問題を1行ずつ返す(空なら合格)。"""
    probs: list[str] = []
    items = cat.get("items") or []
    ids = [it.get("id") for it in items]
    if len(ids) != len(set(ids)):
        probs.append("id が重なっている")
    known = set(ids)
    rules = cat.get("env_rules") or {}
    allowed, never = set(rules.get("allowed_names") or []), set(rules.get("never_set") or [])
    if "ANTHROPIC_API_KEY" not in never:
        probs.append("env_rules.never_set に ANTHROPIC_API_KEY が無い")
    if allowed & never:
        probs.append(f"allowed と never_set が重なる: {sorted(allowed & never)}")
    for n in allowed | never:
        if not _ENV_NAME.match(n):
            probs.append(f"環境変数の名前が変: {n}")
    for it in items:
        i = it.get("id", "?")
        for f in REQUIRED_FIELDS:
            if f not in it or it[f] in ("", None):
                probs.append(f"{i}: {f} が無い")
        if it.get("kind") not in KINDS:
            probs.append(f"{i}: kind が変")
        if it.get("stage") not in STAGE_ORDER:
            probs.append(f"{i}: stage が変")
        if not str(it.get("url", "")).startswith("https://"):
            probs.append(f"{i}: url が https でない")
        if not isinstance(it.get("minutes"), int) or not 0 < it["minutes"] <= 60:
            probs.append(f"{i}: minutes は 1〜60 の整数")
        needs = it.get("needs") or {}
        for k in ("phone", "card", "admin"):
            if not isinstance(needs.get(k), bool):
                probs.append(f"{i}: needs.{k} が真偽でない")
        det = it.get("detect") or {}
        if set(det) - DETECT_KEYS:
            probs.append(f"{i}: detect に知らない鍵 {sorted(set(det) - DETECT_KEYS)}")
        if "probe" in det and det["probe"] not in PROBES:
            probs.append(f"{i}: probe {det['probe']} はスクリプトに無い")
        for e in det.get("env") or []:
            if not _ENV_NAME.match(e) or e in never:
                probs.append(f"{i}: detect.env が変: {e}")
        for e in it.get("env_vars") or []:
            if e not in allowed:
                probs.append(f"{i}: env_vars {e} が allowed_names に無い")
        for d in it.get("depends_on") or []:
            if d not in known:
                probs.append(f"{i}: depends_on {d} が無い")
        inst = it.get("install")
        if it.get("kind") == "tool":
            if not inst or inst.get("method") not in METHODS:
                probs.append(f"{i}: install.method が変")
            elif inst["method"] == "winget" and not _SAFE_ARG.match(str(inst.get("winget_id", ""))):
                probs.append(f"{i}: winget_id が変")
            elif inst["method"] in ("npm_global", "uv_tool") and not _PKG.match(str(inst.get("package", ""))):
                probs.append(f"{i}: package が変")
            elif inst["method"] == "uv_python" and not _SAFE_ARG.match(str(inst.get("version", ""))):
                probs.append(f"{i}: version が変")
        elif inst:
            probs.append(f"{i}: tool 以外に install は書かない")
        if it.get("kind") == "account" and not any(w in it.get("stop_at", "") for w in ("本人", "止め")):
            probs.append(f"{i}: stop_at に「本人」か「止め」が無い(押す直前で渡す)")
        if it.get("after") and it["after"] not in known:
            probs.append(f"{i}: after {it['after']} が無い")
    return probs


def summarize(doctor: dict, cat: dict | None = None, include_optional: bool = False) -> dict:
    """doctor の JSON(pc_ai_doctor.ps1 -Json)から、段ごとの残りと分を出す。"""
    cat = cat or load_catalog()
    by_id = {it["id"]: it for it in cat["items"]}
    stages: dict[str, dict] = {s: {"todo": [], "unknown": [], "minutes": 0} for s in STAGE_ORDER}
    for row in doctor.get("items") or []:
        it = by_id.get(row.get("id"))
        if not it or row.get("status") == "ok":
            continue
        if not (it["required"] or include_optional):
            continue
        s = stages[it["stage"]]
        s["unknown" if row.get("status") == "unknown" else "todo"].append(it["id"])
        s["minutes"] += int(it["minutes"])
    missing_required = [r["id"] for r in doctor.get("items") or []
                        if r.get("status") == "missing" and by_id.get(r.get("id"), {}).get("required")]
    return {"stages": stages, "missing_required": missing_required,
            "minutes": sum(s["minutes"] for s in stages.values())}


def report_markdown(doctor: dict, cat: dict | None = None, include_optional: bool = False) -> str:
    cat = cat or load_catalog()
    by_id = {it["id"]: it for it in cat["items"]}
    names = {s["id"]: s["name"] for s in cat.get("stages") or []}
    sm = summarize(doctor, cat, include_optional)
    lines = ["| 段 | 残り | 分からない(本人と確かめる) | 分〔推定〕 |", "|---|---|---|---|"]
    for sid in STAGE_ORDER:
        s = sm["stages"][sid]
        lines.append(f"| {sid} {names.get(sid, '')} | {', '.join(s['todo']) or '-'} | {', '.join(s['unknown']) or '-'} | {s['minutes']} |")
    lines.append(f"| 計 | | | {sm['minutes']} |")
    if sm["missing_required"]:
        lines += ["", "必須で無いもの:"]
        lines += [f"- {i}: {by_id[i]['name']} — {by_id[i]['why']}(止める所: {by_id[i]['stop_at']})" for i in sm["missing_required"]]
    return "\n".join(lines) + "\n"
