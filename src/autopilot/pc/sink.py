"""書く口(設計 3.1 の 2)。書いてよいのは、始めに決めた根(KB と 作業)の中だけ。

- 書く前に resolve() して、根の中かを確かめる。外なら SinkError。`..`・絶対パス・リンクの先も同じ。
- 根から先のフォルダに、記号リンク・ジャンクションが 1つでもあれば断る(追わない)。
- 名前は Windows で使える形に直す(safe_name)。
- 消すのも、ここだけ(remove・rmtree。根の中だけ)。
"""
from __future__ import annotations

import os
import re
import shutil
import stat as _stat
import tempfile
from pathlib import Path

_BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
_JUNCTION_TAGS = (0xA0000003, 0xA000000C)


class SinkError(PermissionError):
    """書いてよい根の外に書こうとした。"""


def safe_name(name: str, max_len: int = 80, fallback: str = "untitled") -> str:
    """Windows のファイル名に使える形にする(\\/:*?"<>| と制御文字 → _・末尾の点と空白を外す・予約名)。"""
    s = _BAD_CHARS.sub("_", str(name or "")).strip()
    s = re.sub(r"[ \t\r\n]+", " ", s)
    if len(s) > max_len:
        s = s[:max_len]
    s = s.rstrip(" .")
    if not s:
        s = fallback
    if s.split(".")[0].upper() in _RESERVED:
        s = "_" + s
    return s


def _is_link(p: Path) -> bool:
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return False
    tag = int(getattr(st, "st_reparse_tag", 0) or 0)
    return _stat.S_ISLNK(st.st_mode) or tag in _JUNCTION_TAGS


class Sink:
    """Sink(kb_root, work_root, ...)。根はフォルダとして作る(根そのものは、呼ぶ人が選んだ場所)。"""

    def __init__(self, *roots):
        if not roots:
            raise ValueError("根が 1つも無い")
        self.roots: list[Path] = []
        self._given: dict[Path, list[Path]] = {}
        for r in roots:
            r = Path(r)
            if not r.is_absolute():
                raise SinkError("根は絶対パスで渡す")
            r.mkdir(parents=True, exist_ok=True)
            if _is_link(r):
                raise SinkError("根がリンク・ジャンクション")
            rr = r.resolve()
            self.roots.append(rr)
            self._given.setdefault(rr, []).append(Path(os.path.normpath(str(r))))

    # ---- 検査
    def _root_of(self, target: Path) -> Path:
        for r in self.roots:
            if target == r or r in target.parents:
                return r
        raise SinkError(f"書いてよい根の外: {target.name}")

    def path(self, p, base=None) -> Path:
        """書いてよい場所かを確かめて、絶対パスを返す(sqlite3.connect などに渡すとき)。"""
        p = Path(p)
        if not p.is_absolute():
            p = Path(base or self.roots[0]) / p
        lexical = Path(os.path.normpath(str(p)))
        # 1) 字面の上で根の中か(`..` は normpath で畳まれる)。根の字面は resolve 前後の両方で見る
        lex_root = None
        for r in self.roots:
            for rr in {r, *self._raw_roots(r)}:
                if lexical == rr or rr in lexical.parents:
                    lex_root = rr
                    break
            if lex_root is not None:
                break
        if lex_root is None:
            raise SinkError(f"書いてよい根の外: {p.name}")
        # 2) 根から先の字面の各段に、リンク・ジャンクションが無い
        cur = lexical
        while cur != lex_root:
            if _is_link(cur):
                raise SinkError(f"リンク・ジャンクションの中: {cur.name}")
            cur = cur.parent
        # 3) 実体でも根の中
        target = lexical.resolve()
        self._root_of(target)
        return target

    def _raw_roots(self, r: Path) -> list[Path]:
        return [x for x in getattr(self, "_given", {}).get(r, [])]

    def mkdir(self, p, base=None) -> Path:
        t = self.path(p, base)
        t.mkdir(parents=True, exist_ok=True)
        return t

    # ---- 書く
    def write_bytes(self, p, data: bytes, base=None) -> Path:
        t = self.path(p, base)
        t.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(t.parent))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.replace(tmp, t)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return t

    def write_text(self, p, text: str, base=None) -> Path:
        return self.write_bytes(p, str(text).replace("\r\n", "\n").encode("utf-8"), base)

    def append_text(self, p, text: str, base=None) -> Path:
        t = self.path(p, base)
        t.parent.mkdir(parents=True, exist_ok=True)
        with open(t, "a", encoding="utf-8", newline="\n") as f:
            f.write(text)
        return t

    # ---- 自分の出力を読む(PC のファイルは safe_fs で読む)
    def read_text(self, p, base=None, default: str | None = None) -> str | None:
        t = self.path(p, base)
        if not t.exists():
            return default
        with open(t, encoding="utf-8") as f:
            return f.read()

    def exists(self, p, base=None) -> bool:
        return self.path(p, base).exists()

    def glob(self, p, pattern: str = "*", base=None) -> list[Path]:
        """根の中のフォルダを並べる(自分の出力だけ)。"""
        t = self.path(p, base)
        return sorted(t.glob(pattern)) if t.is_dir() else []

    # ---- 消す(根の中だけ。根そのものは rmtree(root, allow_root=True) のときだけ)
    def remove(self, p, base=None) -> None:
        t = self.path(p, base)
        if t in self.roots:
            raise SinkError("根そのものは remove しない")
        if t.exists():
            os.unlink(t)

    def rmtree(self, p, base=None, allow_root: bool = False) -> None:
        t = self.path(p, base)
        if t in self.roots and not allow_root:
            raise SinkError("根そのものは消さない(allow_root が要る)")
        if t.exists():
            shutil.rmtree(t)
