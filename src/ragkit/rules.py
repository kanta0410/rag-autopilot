"""適用判定（ルール。LLM は使わない）。ドメイン設定 applicability があるときだけ働く。

例: 「通知（サービス速報・改定通知など）の対象条件（機種・ロット・版）に、質問の機体が入るか」。
通知チャンクの本文にある表（| 項目 | 値 |）から条件を読み、質問と台帳から取った事実と突き合わせ、
対象 / 対象外 / 不明（情報不足）の3つを返す。特定の会社の用語はコードに無く、全部 domain の設定。

applicability の書き方（domain/example.yaml を見る）:
  notice_doc_type: 条件表を持つチャンクの doc_type
  facts: [{name, kind: set|range|version_range, query_pattern, row_label, value_pattern}]
  ledger: {doc_type, unit_pattern, id_column, columns: {fact名: 列名}}   # 任意: 機体ID → 事実
"""
from __future__ import annotations

import re

from .domain import Domain


def md_rows(body: str):
    rows = []
    for line in body.splitlines():
        if line.startswith("|") and not line.startswith("|---"):
            rows.append([c.strip() for c in line.strip("|").split("|")])
    return rows


def _ver(s: str):
    return tuple(int(x) for x in re.findall(r"\d+", s))


def _lot(s: str):
    m = re.match(r"([A-Za-z]*)(\d+)$", s)
    return (m.group(1), int(m.group(2))) if m else (s, -1)


def load_notices(db, domain: Domain) -> dict:
    cfg = domain.applicability or {}
    out = {}
    for r in db.execute("SELECT primary_code, body, page_start, doc_name FROM chunks WHERE doc_type=?", (cfg.get("notice_doc_type"),)):
        if not r["primary_code"]:
            continue
        cond = {"page": r["page_start"], "doc": r["doc_name"], "conds": {}}
        for row in md_rows(r["body"]):
            if len(row) < 2:
                continue
            for f in cfg.get("facts", []):
                if row[0] == f["row_label"]:
                    cond["conds"][f["name"]] = re.findall(f["value_pattern"], row[1])
        if not cond["conds"]:
            continue   # 条件表の無い節（優先関係・参考など）で、条件表の節を上書きしない
        out.setdefault(r["primary_code"], cond)
    return out


def load_ledger(db, domain: Domain) -> dict:
    cfg = (domain.applicability or {}).get("ledger")
    if not cfg:
        return {}
    led = {}
    for r in db.execute("SELECT body FROM chunks WHERE doc_type=?", (cfg["doc_type"],)):
        rows = md_rows(r["body"])
        if not rows or cfg["id_column"] not in rows[0]:
            continue
        h = rows[0]
        for row in rows[1:]:
            d = dict(zip(h, row))
            led[d[cfg["id_column"]]] = {name: d.get(col) for name, col in cfg["columns"].items()}
    return led


def facts_from_query(domain: Domain, q: str, ledger: dict, alias_values: dict | None = None) -> dict:
    cfg = domain.applicability or {}
    qn = domain.norm(q)
    f = {"source": {}}
    for fc in cfg.get("facts", []):
        m = re.search(fc["query_pattern"], qn)
        f[fc["name"]] = (m.group(1) if m and m.groups() else m.group(0)) if m else None
        if m:
            f["source"][fc["name"]] = "質問"
        elif alias_values and alias_values.get(fc["name"]):
            f[fc["name"]] = alias_values[fc["name"]]
            f["source"][fc["name"]] = "質問（別名）"
    lg = cfg.get("ledger")
    if lg:
        m = re.search(lg["unit_pattern"], qn)
        if m and m.group(0) in ledger:
            u = m.group(0)
            f["unit"] = u
            for k, v in ledger[u].items():
                if not f.get(k) and v:
                    f[k], f["source"][k] = v, f"台帳（{u}）"
    return f


def judge(domain: Domain, cond: dict, f: dict):
    cfg = domain.applicability or {}
    reasons, missing = [], []
    for fc in cfg.get("facts", []):
        vals = cond["conds"].get(fc["name"])
        if not vals:
            continue
        v = f.get(fc["name"])
        label = fc["name"]
        if not v:
            missing.append(label)
            continue
        if fc["kind"] == "set":
            if v not in vals:
                reasons.append(f"{label} {v} は対象（{'/'.join(vals)}）外")
        elif fc["kind"] == "range" and len(vals) == 2:
            lo, hi = _lot(vals[0]), _lot(vals[1])
            x = _lot(v)
            if not (x[0] == lo[0] and lo[1] <= x[1] <= hi[1]):
                reasons.append(f"{label} {v} は対象（{vals[0]}〜{vals[1]}）外")
        elif fc["kind"] == "version_range" and len(vals) == 2:
            if not (_ver(vals[0]) <= _ver(v) <= _ver(vals[1])):
                reasons.append(f"{label} {v} は対象（{vals[0]}〜{vals[1]}）外")
    if reasons:
        return "対象外", reasons
    if missing:
        return "不明", [f"{'・'.join(missing)}が分からない"]
    return "対象", ["条件がすべて対象に入る"]


def applicability_notes(db, domain: Domain, q: str, alias_values: dict | None = None):
    if not domain.applicability:
        return [], {}
    notices = load_notices(db, domain)
    f = facts_from_query(domain, q, load_ledger(db, domain), alias_values)
    notes = []
    names = [fc["name"] for fc in domain.applicability.get("facts", [])]
    for nid, cond in notices.items():
        verdict, why = judge(domain, cond, f)
        src = ", ".join(f"{k}={f[k]}（{f['source'][k]}）" for k in names if f.get(k))
        notes.append({"notice": nid, "verdict": verdict, "why": why, "facts": src or "なし",
                      "page": cond["page"], "doc": cond["doc"]})
    return notes, f


def notes_shown(domain: Domain, q: str, notes: list, facts: dict) -> list:
    """判定をプロンプトに入れるのは、質問が通知に触れる／質問自身が条件の値を書いているときだけ。"""
    cfg = domain.applicability or {}
    if not notes:
        return []
    qn = domain.norm(q)
    asked = bool(cfg.get("ask_regex") and re.search(cfg["ask_regex"], qn))
    explicit = any(facts.get("source", {}).get(fc["name"], "").startswith("質問") for fc in cfg.get("facts", []))
    return notes if (asked or explicit) else []
