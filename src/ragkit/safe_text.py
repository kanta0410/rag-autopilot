"""信頼できない入力を、注入が届きにくい形にそろえる。

資料の本文・利用者の質問はデータである。プロンプトの区切り、パス、正規表現、
FTS / LIKE、YAML、子プロセスの引数に、そのまま載せない。
"""
from __future__ import annotations

import os
import re
from pathlib import Path, PurePosixPath

# プロンプト側が区切りに使う印。本文に同じ印があっても、区切りとして読ませない。
DATA_MARKERS = (
    "【資料",
    "【質問】",
    "【適用判定】",
    "【証拠",
    "【仮回答】",
    "【不足",
    "【副問い",
    "【模範解答】",
    "【システムの答え】",
    "【正解チャンク",
    "【expect_refuse】",
    "【システムが引用",
    "<documents>",
    "</documents>",
    "<data>",
    "</data>",
    "```",
)

_MAX_PATTERN = 400
_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,80}$")
_TOOL = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:\([^)\n\r,]{0,180}\))?$")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_FENCE_TAG = re.compile(r"^[a-z][a-z0-9-]{0,24}$")
_SQL_TYPES = {"INTEGER", "TEXT", "REAL"}


def as_data(text, limit: int | None = None) -> str:
    """区切り文字を壊して、データとして埋められる文字列にする。None は空。"""
    s = "" if text is None else text if isinstance(text, str) else str(text)
    s = s.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    for tok in DATA_MARKERS:
        if tok in s:
            s = s.replace(tok, tok[0] + "･" + tok[1:])
    if limit is not None and limit >= 0 and len(s) > limit:
        s = s[:limit]
    return s


def one_line(text, limit: int = 200) -> str:
    """見出し1行に載せる値。改行でプロンプトの区切りを増やさせない。"""
    return " ".join(as_data(text).split())[:limit]


def fence(tag: str, text, limit: int | None = None) -> str:
    """データ区画。中の閉じタグは as_data が壊してある。"""
    if not _FENCE_TAG.fullmatch(tag or ""):
        raise ValueError("データ区画の名前が不正です")
    return f"<{tag}>\n{as_data(text, limit)}\n</{tag}>"


def clamp_int(value, default: int = 5, lo: int = 1, hi: int = 20) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, n))


def safe_model(model: str) -> str:
    """claude --model に渡す名前。先頭が - の値は別のオプションになりうる。"""
    if not isinstance(model, str) or not _MODEL.fullmatch(model):
        raise ValueError("モデル名が不正です")
    return model


def safe_argv0(exe: str) -> str:
    if not isinstance(exe, str) or not exe.strip() or exe.startswith("-") or any(c in exe for c in "\x00\n\r"):
        raise ValueError("実行ファイルの指定が不正です")
    return exe


def safe_tool_names(names) -> list[str]:
    """--tools の値。カンマや改行で別の道具・別の引数に割れない名前だけ。"""
    out = []
    for n in names or []:
        if not isinstance(n, str) or not _TOOL.fullmatch(n):
            raise ValueError("道具の名前が不正です")
        out.append(n)
    return out


def sql_ident(name: str) -> str:
    if not isinstance(name, str) or not _IDENT.fullmatch(name):
        raise ValueError("SQL の識別子が不正です")
    return name


def sql_type(typ: str) -> str:
    if typ not in _SQL_TYPES:
        raise ValueError("SQL の型が不正です")
    return typ


def like_contains(fragment: str) -> str:
    """LIKE の部分一致。% と _ はリテラル（ワイルドカードにしない）。"""
    s = str(fragment or "")
    s = s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{s}%"


def load_yaml(text: str):
    """YAML は SafeLoader だけ。!!python タグは実行しない。"""
    import yaml
    return yaml.safe_load(text)


def within_root(root, path) -> bool:
    """解決したあとの実体が root の中か。外を指す記号リンクは False。"""
    try:
        root_r = Path(root).resolve()
        target = Path(path).resolve()
        target.relative_to(root_r)
    except (OSError, ValueError):
        return False
    return True


def safe_rel(root, rel: str) -> Path:
    """root の中に収まる相対パスだけを返す。.. と絶対パスは拒否する。"""
    root_p = Path(root).resolve()
    if not isinstance(rel, str) or not rel or "\x00" in rel or rel.startswith(("/", "\\")):
        raise ValueError("パスが不正です")
    parts = PurePosixPath(rel.replace("\\", "/")).parts
    if not parts or any(p in ("", ".", "..") for p in parts):
        raise ValueError("パスが不正です")
    dest = root_p.joinpath(*parts)
    try:
        dest.resolve().relative_to(root_p)
    except (OSError, ValueError):
        raise ValueError("パスが外を指しています") from None
    return dest


def iter_files(root) -> list[Path]:
    """root の中のファイル。中の記号リンクのディレクトリには降りない。

    返すパスは、渡された root につないだもの（relative_to(root) が使える）。
    root 自身が記号リンクでも、その先の中身は読む。
    """
    root = Path(root)
    if not root.is_dir():
        return []
    real = root.resolve()
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(real, followlinks=False):
        kept = []
        for d in sorted(dirnames):
            if (Path(dirpath) / d).is_symlink():
                continue
            kept.append(d)
        dirnames[:] = kept
        base = Path(dirpath)
        for name in sorted(filenames):
            rel = (base / name).relative_to(real)
            found.append(root / rel)
    return found


def _skip_class(s: str, i: int) -> int:
    """s[i] が '[' のとき、文字クラスの次の位置を返す。"""
    n = len(s)
    i += 1
    if i < n and s[i] == "^":
        i += 1
    while i < n:
        if s[i] == "\\" and i + 1 < n:
            i += 2
            continue
        if s[i] == "]":
            return i + 1
        i += 1
    return n


def _has_open_quantifier(s: str) -> bool:
    i, n = 0, len(s)
    while i < n:
        if s[i] == "\\" and i + 1 < n:
            i += 2
            continue
        if s[i] == "[":
            i = _skip_class(s, i)
            continue
        if s[i] in "+*":
            return True
        if s[i] == "{":
            m = re.match(r"\{(\d*),(\d*)\}", s[i:])
            if m and m.group(2) == "":
                return True
            if m:
                i += m.end()
                continue
        i += 1
    return False


def _has_alternation(s: str) -> bool:
    i, n = 0, len(s)
    while i < n:
        if s[i] == "\\" and i + 1 < n:
            i += 2
            continue
        if s[i] == "[":
            i = _skip_class(s, i)
            continue
        if s[i] == "|":
            return True
        i += 1
    return False


def _starts_with_open_quantifier(s: str) -> bool:
    if s.startswith("+") or s.startswith("*"):
        return True
    m = re.match(r"\{(\d*),(\d*)\}", s)
    return bool(m and m.group(2) == "")


def _scan_groups(s: str) -> bool:
    """量化されたグループの中に、開いた繰り返しまたは選択があるか。"""
    i, n = 0, len(s)
    while i < n:
        if s[i] == "\\" and i + 1 < n:
            i += 2
            continue
        if s[i] == "[":
            i = _skip_class(s, i)
            continue
        if s[i] != "(":
            i += 1
            continue
        depth = 1
        j = i + 1
        while j < n and depth:
            if s[j] == "\\" and j + 1 < n:
                j += 2
                continue
            if s[j] == "[":
                j = _skip_class(s, j)
                continue
            if s[j] == "(":
                depth += 1
            elif s[j] == ")":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if j >= n or s[j] != ")":
            return False
        inner = s[i + 1:j]
        after = s[j + 1:]
        if _starts_with_open_quantifier(after) and (_has_open_quantifier(inner) or _has_alternation(inner)):
            return True
        if _scan_groups(inner):
            return True
        i = j + 1
    return False


def regex_problem(pattern) -> str | None:
    """使ってよい正規表現なら None。空・長すぎ・コンパイル不能・ReDoS の形は理由。"""
    if pattern is None:
        return None
    if not isinstance(pattern, str):
        return "文字列ではない"
    if pattern == "":
        return "空"
    if len(pattern) > _MAX_PATTERN:
        return "長すぎる"
    if "\x00" in pattern:
        return "NUL を含む"
    try:
        re.compile(pattern)
    except re.error as e:
        return f"コンパイルできない: {e}"
    if _scan_groups(pattern):
        return "入れ子の繰り返し（ReDoS の形）"
    return None
