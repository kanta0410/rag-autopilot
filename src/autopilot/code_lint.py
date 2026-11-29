"""改善役が足した行の検査（DESIGN S7 の G1 (2)・(4)・6章の層 5）。文字の並びを見るだけ。

- `lint_added_lines`: ホーム・環境変数・リポジトリの外のパス・子プロセス・ネットワーク・動的な実行があれば違反。
- `memorized`: dev の質問文・模範解答の 12字以上の一致（丸暗記）があれば違反。
相手は LLM の近道で、攻撃者ではない。わざと隠した書き方（文字をつなぐなど）は通り抜けうる（6章の「残る穴」）。
"""
from __future__ import annotations

import re

# (名前, 正規表現)。足した 1行ごとに当てる
LINT_RULES: list[tuple[str, re.Pattern]] = [(n, re.compile(p)) for n, p in [
    ("ホームの読み取り", r"Path\.home\s*\(|\bexpanduser\b|os\.path\.expanduser"),
    ("環境変数の読み取り", r"\bos\.environ\b|\bgetenv\s*\(|\bos\.putenv\b|\benviron\.get\b"),
    ("子プロセス", r"\bsubprocess\b|\bos\.system\s*\(|\bPopen\b|\bos\.popen\b|\bos\.exec[lv]p?e?\s*\(|\bpty\.spawn"),
    ("ネットワーク", r"\bsocket\b|\burllib\b|\bhttp\.(client|server)\b|^\s*(import|from)\s+http\b|\brequests\b|\bhttpx\b"
                  r"|\baiohttp\b|\bftplib\b|\bsmtplib\b|\bparamiko\b|\bwebsocket"),
    ("動的な実行", r"(?<![\w.])(eval|exec)\s*\(|__import__|\bimportlib\b|\bctypes\b|\bpickle\.loads?\b|\bmarshal\.loads?\b"),
    ("自動化の置き場", r"\.rag-autopilot|\.autopilot\b|\bshadow\.git\b"),
    ("リポジトリの外のパス", r"(\.\.[\\/]){2,}|\.\.[\\/]\.\.|[\"'][A-Za-z]:[\\/]|[\"']~[\\/]|[\"']/(Users|home|etc|var|tmp|root|mnt)\b"
                      r"|\\\\[A-Za-z0-9_.-]+\\[A-Za-z0-9$_.-]+"),
]]


def _is_comment(path: str, line: str) -> bool:
    return path.endswith(".py") and line.lstrip().startswith("#")


def lint_added_lines(added: dict[str, list[str]]) -> list[str]:
    """違反の一覧（空なら合格）。足した行の本文は載せない（長くなる・held-out 断片を広げないため）。"""
    out: list[str] = []
    for path, lines in sorted(added.items()):
        for i, line in enumerate(lines, 1):
            if _is_comment(path, line):
                continue
            for name, rx in LINT_RULES:
                if rx.search(line):
                    out.append(f"{path} の足した {i} 行目: {name}")
                    break
    return out


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _windows(s: str, n: int):
    for i in range(0, len(s) - n + 1):
        yield s[i:i + n]


def memorized(added: dict[str, list[str]], dev_rows: list[dict], min_chars: int = 12) -> list[str]:
    """足した行が、dev の質問文・模範解答の `min_chars` 字以上の一致を含めば違反（丸暗記）。空白は無視して数える。"""
    out: list[str] = []
    for path, lines in sorted(added.items()):
        text = _norm("".join(lines))
        if len(text) < min_chars:
            continue
        grams = set(_windows(text, min_chars))
        hit = None
        for r in dev_rows:
            for key in ("q", "answer"):
                s = _norm(r.get(key) or "")
                if len(s) < min_chars:
                    continue
                if any(w in grams for w in _windows(s, min_chars)):
                    hit = (r.get("id"), key)
                    break
            if hit:
                break
        if hit:
            kind = "質問文" if hit[1] == "q" else "模範解答"
            out.append(f"{path}: dev の{kind}（{hit[0]}）と {min_chars}字以上の一致（丸暗記）")
    return out
