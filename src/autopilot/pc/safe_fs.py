"""読む口(設計 3.1 の 1・3.2)。PC のファイルに触るのは、このモジュールの walk・stat・open_ro だけ。

- walk: os.scandir で歩く。記号リンク・ジャンクション(再解析点)は追わない。skip_dir で枝を切る(開かない)。
- stat: lstat。大きさ・更新日時(ns)・属性。クラウドだけの物を見分ける。
- open_ro: open(p, "rb") だけ。クラウドだけの物は開かない(CloudOnly)。開いたパスは OPEN_LOG に残る(テスト用)。
- 長いパス(Windows で 248 字以上)は `\\\\?\\` を付けて開く。
"""
from __future__ import annotations

import os
import stat as _stat
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Callable, Iterator

# Windows のファイル属性(winnt.h)
FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
CLOUD_ONLY_MASK = FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS

LONG_PATH_AT = 248

OPEN_LOG: list[str] = []          # open_ro で開いたパス(テストが「開かれていない」を確かめる)
_LOG_LOCK = threading.Lock()


class CloudOnly(OSError):
    """クラウドだけにあるファイル。開くとダウンロードが起きるので開かない。"""


class NotAFile(OSError):
    """ふつうのファイルではない(フォルダ・リンク・装置)。"""


@dataclass(frozen=True)
class FileInfo:
    path: Path
    size: int
    mtime_ns: int
    attrs: int
    is_link: bool
    cloud_only: bool

    @property
    def mtime(self) -> float:
        return self.mtime_ns / 1e9


def _file_attributes(st: os.stat_result) -> int:
    """属性を返す(Windows 以外は 0)。テストはこれを差し替えて、クラウドだけの印を偽る。"""
    return int(getattr(st, "st_file_attributes", 0) or 0)


def is_cloud_only_attrs(attrs: int) -> bool:
    return bool(attrs & CLOUD_ONLY_MASK)


def os_path(p) -> str:
    """OS に渡す文字列。Windows で長いパスは \\\\?\\ を付ける(日本語・空白はそのまま)。"""
    s = str(Path(p).absolute()) if not isinstance(p, str) else os.path.abspath(p)
    if os.name == "nt" and len(s) >= LONG_PATH_AT and not s.startswith("\\\\?\\"):
        s = "\\\\?\\UNC\\" + s[2:] if s.startswith("\\\\") else "\\\\?\\" + s
    return s


IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003   # ジャンクション
IO_REPARSE_TAG_SYMLINK = 0xA000000C


def _is_link(st: os.stat_result, attrs: int) -> bool:
    """記号リンク・ジャンクションか。OneDrive などのクラウドの印(別の再解析タグ)はリンクとしない。"""
    tag = int(getattr(st, "st_reparse_tag", 0) or 0)
    return _stat.S_ISLNK(st.st_mode) or tag in (IO_REPARSE_TAG_MOUNT_POINT, IO_REPARSE_TAG_SYMLINK)


def stat(path) -> FileInfo:
    """lstat(リンクは追わない)。"""
    st = os.lstat(os_path(path))
    attrs = _file_attributes(st)
    return FileInfo(path=Path(path), size=int(st.st_size), mtime_ns=int(st.st_mtime_ns), attrs=attrs,
                    is_link=_is_link(st, attrs), cloud_only=is_cloud_only_attrs(attrs))


def walk(root, skip_dir: Callable[[Path], bool] | None = None,
         on_error: Callable[[Path, OSError], None] | None = None) -> Iterator[FileInfo]:
    """root の下のふつうのファイルを順に返す。リンク・ジャンクションの先には入らない。

    skip_dir(フォルダのパス) が True の枝は、中を見ない(開かない・数えない)。
    """
    stack = [Path(root)]
    while stack:
        d = stack.pop()
        try:
            it = os.scandir(os_path(d))
        except OSError as e:
            if on_error:
                on_error(d, e)
            continue
        with it:
            entries = sorted(it, key=lambda e: e.name)
        subdirs = []
        for e in entries:
            p = d / e.name
            try:
                st = e.stat(follow_symlinks=False)
            except OSError as ex:
                if on_error:
                    on_error(p, ex)
                continue
            attrs = _file_attributes(st)
            link = _is_link(st, attrs) or e.is_symlink() or bool(getattr(e, "is_junction", lambda: False)())
            if _stat.S_ISDIR(st.st_mode):
                if link or (skip_dir and skip_dir(p)):
                    continue
                subdirs.append(p)
            elif _stat.S_ISREG(st.st_mode) and not link:
                yield FileInfo(path=p, size=int(st.st_size), mtime_ns=int(st.st_mtime_ns), attrs=attrs,
                               is_link=False, cloud_only=is_cloud_only_attrs(attrs))
        stack.extend(reversed(subdirs))


def open_ro(path, allow_cloud: bool = False) -> BinaryIO:
    """読むだけで開く("rb")。クラウドだけの物は allow_cloud が無ければ開かない。"""
    info = stat(path)
    if info.is_link:
        raise NotAFile(f"リンクは開かない: {Path(path).name}")
    if info.cloud_only and not allow_cloud:
        raise CloudOnly(f"クラウドだけのファイルは開かない: {Path(path).name}")
    with _LOG_LOCK:
        OPEN_LOG.append(str(Path(path)))
    return open(os_path(path), "rb")


def read_bytes(path, limit: int | None = None, allow_cloud: bool = False) -> bytes:
    with open_ro(path, allow_cloud=allow_cloud) as f:
        return f.read() if limit is None else f.read(limit)
