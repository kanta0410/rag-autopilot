"""除外と許可の決まり(設計 3.4)。名前だけで決める。中身は開かない。"""
from __future__ import annotations

import fnmatch
import os
from pathlib import Path
from typing import Callable

READ_EXTS = {".txt", ".md", ".docx", ".pdf", ".pptx", ".xlsx"}

# 種類 -> フォルダ名の glob(小文字)
_DIR_RULES: list[tuple[str, tuple[str, ...]]] = [
    ("鍵", (".ssh", ".gnupg", ".aws", ".azure", ".kube", ".docker", ".secrets", "01-private")),
    ("パスワード管理", ("keepass*", "1password*", "bitwarden*", "lastpass*", ".password-store")),
    ("ブラウザ", ("user data", "mozilla", "edge", "bravesoftware")),
    ("メール", ("outlook ファイル", "outlook files", "thunderbird")),
    ("システム", ("appdata", "application data", "local settings", "$recycle.bin", "system volume information",
                "windows", "program files*", "programdata", ".git", "node_modules", ".venv", "__pycache__",
                ".claude")),
    ("共有", ("共有ドライブ", "shared drives", ".shortcut-targets-by-id", "onedrive - *")),
]

# 種類 -> ファイル名の glob(小文字に当てる)
_FILE_EXCLUDE: list[tuple[str, tuple[str, ...]]] = [
    ("鍵", (".env*", "*.pem", "*.key", "*.pfx", "*.p12", "*.ppk", "id_*", "*.keystore", "*.jks",
          "*credentials*", "*token*", "*.ovpn", "*.rdp")),
    ("パスワード管理", ("*.kdbx", "*.kdb", "*password*", "*passwd*", "*パスワード*", "*暗証*", "*recovery*code*",
                  "wallet.dat")),
    ("ブラウザ", ("cookies", "login data", "*.sqlite", "places.*")),
    ("メール", ("*.pst", "*.ost", "*.eml", "*.msg", "*.mbox")),
]

# 種類 -> (ファイル名の glob, skip の理由)
_FILE_SKIP: list[tuple[str, str]] = [
    ("~$*", "lock"), ("*.tmp", "tmp"), ("desktop.ini", "system"), ("thumbs.db", "system"), ("*.lnk", "system"),
]

REVIEW_WORDS = ("履歴書", "源泉", "確定申告", "給与", "通帳", "口座", "保険証", "診断", "パスポート", "免許",
                "マイナンバー", "契約書", "請求書", "見積")


def dir_excluded(name: str) -> str | None:
    n = name.lower()
    for kind, pats in _DIR_RULES:
        for p in pats:
            if fnmatch.fnmatchcase(n, p):
                return kind
    return None


def file_class(name: str) -> tuple[str, str | None]:
    n = name.lower()
    for kind, pats in _FILE_EXCLUDE:
        if any(fnmatch.fnmatchcase(n, p) for p in pats):
            return ("exclude", kind)
    for pat, why in _FILE_SKIP:
        if fnmatch.fnmatchcase(n, pat):
            return ("skip", why)
    ext = os.path.splitext(n)[1]
    if ext in READ_EXTS:
        for w in REVIEW_WORDS:
            if w in name:
                return ("review", w)
        return ("read", None)
    return ("catalog", None)


def _key(p) -> str:
    return os.path.normcase(os.path.abspath(str(p))).rstrip("\\/")


def is_within(child, parent) -> bool:
    c, q = _key(child), _key(parent)
    return c == q or c.startswith(q + os.sep)


def make_skip_dir(extra: list[Path] = ()) -> Callable[[Path], bool]:
    extras = [_key(e) for e in extra]

    def skip(p: Path) -> bool:
        p = Path(p)
        if dir_excluded(p.name):
            return True
        k = _key(p)
        return any(k == e or k.startswith(e + os.sep) for e in extras)

    return skip
