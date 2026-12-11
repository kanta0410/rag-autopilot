"""歩く場所の既定(設計 3.3)。場所は Windows に聞く。"""
from __future__ import annotations

import os
import string
from dataclasses import dataclass
from pathlib import Path

from .rules import is_within, _key

_FOLDERIDS = {
    "Documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "Desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "Downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
}


@dataclass
class ScopeEntry:
    label: str
    path: Path
    default_on: bool
    read_content: bool
    note: str = ""


def known_folder(name: str) -> Path | None:
    fallback = Path.home() / name
    if os.name != "nt" or name not in _FOLDERIDS:
        return fallback
    try:
        import ctypes
        import uuid
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [("d1", wintypes.DWORD), ("d2", wintypes.WORD), ("d3", wintypes.WORD),
                        ("d4", ctypes.c_ubyte * 8)]

        u = uuid.UUID(_FOLDERIDS[name])
        g = GUID.from_buffer_copy(u.bytes_le)
        out = ctypes.c_wchar_p()
        fn = ctypes.windll.shell32.SHGetKnownFolderPath
        fn.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
        hr = fn(ctypes.byref(g), 0, None, ctypes.byref(out))
        try:
            if hr != 0 or not out.value:
                return fallback
            return Path(out.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(out)
    except Exception:
        return fallback


def dedupe_roots(paths: list[Path]) -> list[Path]:
    """ほかの根の中にある根を落とす(同じ根は 1つ)。順番は保つ。"""
    out: list[Path] = []
    seen: set[str] = set()
    for p in paths:
        k = _key(p)
        if k in seen:
            continue
        if any(q is not p and _key(q) != k and is_within(p, q) for q in paths):
            continue
        seen.add(k)
        out.append(Path(p))
    return out


def _find_gdrive() -> list[Path]:
    found: list[Path] = []
    for letter in string.ascii_uppercase[3:]:      # D..Z
        for n in ("マイドライブ", "My Drive"):
            p = Path(f"{letter}:\\") / n
            if p.is_dir():
                found.append(p)
    p = Path.home() / "Google Drive" / "My Drive"
    if p.is_dir():
        found.append(p)
    return found


def is_streaming_root(path) -> bool:
    """Google ドライブの仮想ドライブ(ストリーミング)の「マイドライブ」か(ドライブ文字の直下)。

    ここのファイルは、クラウドだけにあっても属性の印が立たない(実機で確認 2026-12-11)。
    開くとダウンロードが起きるので、属性では見分けず、場所ごと「目録だけ」にする。
    """
    p = Path(path)
    return p.name in ("マイドライブ", "My Drive") and bool(p.anchor) and p.parent == Path(p.anchor)


def default_scope(known: dict[str, Path] | None = None, env: dict | None = None,
                  gdrive_roots: list[Path] | None = None) -> list[ScopeEntry]:
    if known is None:
        known = {n: p for n in ("Documents", "Desktop", "Downloads") if (p := known_folder(n))}
    env = os.environ if env is None else env
    gdrive = _find_gdrive() if gdrive_roots is None else list(gdrive_roots)

    on: list[ScopeEntry] = []
    for key, label in (("Documents", "ドキュメント"), ("Desktop", "デスクトップ"), ("Downloads", "ダウンロード")):
        p = known.get(key)
        if p:
            on.append(ScopeEntry(label, Path(p), True, True))
    if env.get("OneDriveConsumer"):
        on.append(ScopeEntry("OneDrive(個人)", Path(env["OneDriveConsumer"]), True, True))
    for g in gdrive:
        if is_streaming_root(g):
            on.append(ScopeEntry("Google ドライブ", Path(g), True, False,
                                 "目録だけ(中身は読まない。読むフォルダは --add で選ぶ)"))
        else:
            on.append(ScopeEntry("Google ドライブ", Path(g), True, True, "手元にある物だけ読む"))
    on = [e for e in on if e.path.is_dir()]
    keep = {_key(p) for p in dedupe_roots([e.path for e in on])}
    out, used = [], set()
    for e in on:
        k = _key(e.path)
        if k in keep and k not in used:
            used.add(k)
            out.append(e)
    c = env.get("OneDriveCommercial")
    if c and Path(c).is_dir():
        out.append(ScopeEntry("OneDrive(会社・学校)", Path(c), False, False, "他人の資料。足すなら本人が選ぶ"))
    return out


def refuse_reason(path: Path, home: Path) -> str | None:
    s = str(path)
    if s.startswith("\\\\") or s.startswith("//"):
        return "ネットワークの場所"
    p = Path(os.path.abspath(s))
    if p.parent == p:
        return "ドライブの根"
    users = Path(os.path.abspath(str(home))).parent
    if is_within(p, home):
        return None
    if _key(p) == _key(users):
        return "ほかの利用者のフォルダを含む"
    if is_within(p, users):
        rel = _key(p)[len(_key(users)) + 1:].split(os.sep)[0]
        return "Public" if rel == "public" else "ほかの利用者のフォルダ"
    return None
