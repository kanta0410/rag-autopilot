"""ドメイン設定（差し替え可能）。型番・別名・断る条件・適用判定など、会社や資料に固有のものは全部ここ。

汎用コード（src/ragkit）には資料固有のコード・用語を書かない。設定は YAML か JSON。
読む順: 引数 → 環境変数 RAGKIT_DOMAIN → domain/domain.yaml → domain/example.yaml
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .safe_text import load_yaml, regex_problem

ROOT = Path(__file__).resolve().parents[2]

DEFAULT_NORMALIZE = [["‐", "-"], ["－", "-"], ["−", "-"], ["〜", "~"], ["～", "~"]]


@dataclass
class Domain:
    name: str = "default"
    refusal_text: str = "資料からは判断できません。"
    cos_threshold: float = 0.81          # 完全一致0件で、これ未満なら前ゲート G3 で断る（dev で決める）
    doc_no_pattern: str | None = None    # 例: r"(DOC-[A-Z]+-\d{3})\s+(Rev\.[\d.]+)"（1ページ目から取る）
    normalize: list = field(default_factory=lambda: list(DEFAULT_NORMALIZE))
    code_patterns: list = field(default_factory=list)   # [{kind, pattern}]
    strict_kinds: list = field(default_factory=list)    # 資料に無ければ断ってよいコードの種類
    name_only_kinds: list = field(default_factory=list) # 名前だけ出て本文が無いときに断る種類（G2）
    body_question_regex: str | None = None   # G2: 本文の中身を聞く質問
    ledger_question_regex: str | None = None # G2: 台帳で答えられる質問（本文が無くても通す）
    aliases: list = field(default_factory=list)         # [{alias, code}]
    alias_patterns: list = field(default_factory=list)  # [{pattern, alias_group, code_group}] 本文から別名を拾う
    doc_types: list = field(default_factory=list)       # [{file, heading, type, priority}]
    default_doc_type: dict = field(default_factory=lambda: {"type": "文書", "priority": 5})
    system_prompt_extra: str = ""
    coverage_requirements: list = field(default_factory=list)  # [{when, need_doc_type, missing}]
    applicability: dict | None = None
    max_chunk_chars: int = 800
    header_margin: float = 40.0          # ページの上下これ以内の行は見出し・ページ番号として捨てる（pt）
    body_font_ratio: float = 1.12        # 本文の最頻サイズのこの倍以上を見出しとみなす

    # ---- 計算済み（コンパイル）
    _codes: list = field(default_factory=list, repr=False)
    _doc_no: Any = field(default=None, repr=False)

    def __post_init__(self):
        for where, pat in _regex_fields(self):
            if not pat:
                if pat == "" and where.startswith(("code_patterns", "alias_patterns")):
                    raise ValueError(f"{where}: 正規表現を使えません（空）")
                continue
            problem = regex_problem(pat)
            if problem:
                raise ValueError(f"{where}: 正規表現を使えません（{problem}）")
        self._codes = [(c["kind"], re.compile(c["pattern"])) for c in self.code_patterns]
        self._doc_no = re.compile(self.doc_no_pattern) if self.doc_no_pattern else None

    # ---- 正規化とコード抽出
    def norm(self, s: str) -> str:
        s = unicodedata.normalize("NFKC", s or "")
        for a, b in self.normalize:
            s = s.replace(a, b)
        return s

    def extract_codes(self, text: str) -> list[tuple[str, str]]:
        """[(code, kind)] 出現順・重複なし。正規表現だけ（LLM は使わない）。"""
        t = self.norm(text)
        found = []
        for kind, pat in self._codes:
            for m in pat.finditer(t):
                found.append((m.start(), m.group(0), kind))
        found.sort()
        seen, out = set(), []
        for _, c, k in found:
            if c not in seen:
                seen.add(c)
                out.append((c, k))
        return out

    def classify(self, file_name: str, heading: str) -> tuple[str, int | None]:
        for r in self.doc_types:
            if r.get("file") and not re.search(r["file"], file_name or ""):
                continue
            if r.get("heading") and not re.search(r["heading"], heading or ""):
                continue
            return r["type"], r.get("priority")
        d = self.default_doc_type
        return d["type"], d.get("priority")


def _regex_fields(dom: Domain):
    """(場所, パターン)。空は呼び出し側で飛ばす。"""
    yield "doc_no_pattern", dom.doc_no_pattern
    yield "body_question_regex", dom.body_question_regex
    yield "ledger_question_regex", dom.ledger_question_regex
    for i, c in enumerate(dom.code_patterns or []):
        if isinstance(c, dict):
            yield f"code_patterns[{i}]", c.get("pattern")
    for i, a in enumerate(dom.alias_patterns or []):
        if isinstance(a, dict):
            yield f"alias_patterns[{i}]", a.get("pattern")
    for i, d in enumerate(dom.doc_types or []):
        if isinstance(d, dict):
            yield f"doc_types[{i}].file", d.get("file")
            yield f"doc_types[{i}].heading", d.get("heading")
    for i, c in enumerate(dom.coverage_requirements or []):
        if isinstance(c, dict):
            yield f"coverage_requirements[{i}].when", c.get("when")
    app = dom.applicability if isinstance(dom.applicability, dict) else {}
    yield "applicability.ask_regex", app.get("ask_regex")
    for i, f in enumerate(app.get("facts") or []):
        if isinstance(f, dict):
            yield f"applicability.facts[{i}].query_pattern", f.get("query_pattern")
            yield f"applicability.facts[{i}].value_pattern", f.get("value_pattern")
    led = app.get("ledger") if isinstance(app.get("ledger"), dict) else {}
    yield "applicability.ledger.unit_pattern", led.get("unit_pattern")


def _load_file(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".json":
        return json.loads(text)
    return load_yaml(text) or {}


def resolve_path(path: str | os.PathLike | None = None) -> Path:
    if path:
        return Path(path)
    env = os.environ.get("RAGKIT_DOMAIN")
    if env:
        return Path(env)
    mine = ROOT / "domain" / "domain.yaml"
    return mine if mine.exists() else ROOT / "domain" / "example.yaml"


def load_domain(path: str | os.PathLike | None = None) -> Domain:
    p = resolve_path(path)
    d = _load_file(p)
    allowed = set(Domain.__dataclass_fields__) - {"_codes", "_doc_no"}
    unknown = set(d) - allowed
    if unknown:
        raise ValueError(f"{p}: 知らない設定キー {sorted(unknown)}")
    dom = Domain(**d)
    dom.source_path = str(p)  # type: ignore[attr-defined]
    return dom
