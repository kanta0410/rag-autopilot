"""src/autopilot/pc/ の AST の見張り(設計 3.1 の 1・3・4)。テストから呼ぶ。

- 読む口: PC のファイルを開く・歩くのは safe_fs.py だけ(sink.py は自分の出力を読む)。
- 書く口: 書く・消す・名前を変える・属性を変えるのは sink.py だけ。
- LLM に道具を渡さない: spawn_agent・subprocess を pc の中で使わない。

例外: 受け手の名前に "sink" が入る呼び出し(sink.write_text・self.sink.mkdir など)は書く口を通っているので許す。
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

PC_DIR = Path(__file__).resolve().parents[1] / "src" / "autopilot" / "pc"

READ_EXEMPT = {"safe_fs.py", "sink.py"}
WRITE_EXEMPT = {"sink.py"}

OS_READ = {"open", "scandir", "walk", "listdir", "fdopen"}
OS_WRITE = {"remove", "unlink", "rename", "renames", "replace", "rmdir", "removedirs", "utime", "chmod", "lchmod",
            "chown", "makedirs", "mkdir", "truncate", "link", "symlink", "system", "startfile", "popen",
            "open", "fdopen", "write"}
METHOD_READ = {"read_text", "read_bytes", "iterdir", "rglob", "glob"}
METHOD_WRITE = {"write_text", "write_bytes", "touch", "unlink", "rmdir", "rename", "chmod", "lchmod",
                "symlink_to", "hardlink_to", "mkdir", "replace_file"}
BANNED_MODULES = {"shutil", "tempfile", "subprocess"}
# 送信の部品は sink.py も含めて pc の中で使わない(設計 3.7・監査 P15)
NETWORK_MODULES = {"socket", "urllib", "http", "requests", "httpx", "smtplib", "ftplib", "aiohttp", "ssl",
                   "ctypes"}
ALIAS_WATCH = {"os", "shutil", "tempfile", "subprocess", "io", "codecs"}
BANNED_ATTR_ANYWHERE = {"spawn_agent", "run_tree"}


def _recv_name(node: ast.AST) -> str:
    """呼び出しの受け手の最後の名前(self.sink.write_text → 'sink')。"""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Call):
        return _recv_name(node.func)
    return ""


def _open_mode(call: ast.Call) -> str | None:
    if len(call.args) >= 2 and isinstance(call.args[1], ast.Constant):
        return str(call.args[1].value)
    for kw in call.keywords:
        if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
            return str(kw.value.value)
    return None if (len(call.args) >= 2 or any(k.arg == "mode" for k in call.keywords)) else "r"


def check_source(src: str, filename: str) -> list[str]:
    """違反の一覧(空なら合格)。filename はファイル名だけ(例外の判定に使う)。"""
    tree = ast.parse(src)
    hits: list[str] = []
    read_ok = filename in READ_EXEMPT
    write_ok = filename in WRITE_EXEMPT

    def hit(node, msg):
        hits.append(f"{filename}:{getattr(node, 'lineno', '?')}: {msg}")

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                top = a.name.split(".")[0]
                if top in BANNED_MODULES and not write_ok:
                    hit(node, f"import {a.name}")
                if top in NETWORK_MODULES and not (top == "ctypes" and filename == "known_folders.py"):
                    hit(node, f"import {a.name}(送信・低い層の部品)")
                if top in ALIAS_WATCH and a.asname and a.asname != top:
                    hit(node, f"import {a.name} as {a.asname}(別名で見張りを外さない)")
        elif isinstance(node, ast.ImportFrom):
            mod = (node.module or "").split(".")[0]
            if mod in BANNED_MODULES and not write_ok:
                hit(node, f"from {node.module} import")
            if mod in NETWORK_MODULES and not (mod == "ctypes" and filename == "known_folders.py"):
                hit(node, f"from {node.module} import(送信・低い層の部品)")
            if mod in ALIAS_WATCH and any(a.name == "*" for a in node.names):
                hit(node, f"from {node.module} import *")
            if mod == "os" and not write_ok:
                for a in node.names:
                    if a.name in OS_WRITE or a.name in OS_READ:
                        hit(node, f"from os import {a.name}")
        elif isinstance(node, ast.Attribute) and node.attr in BANNED_ATTR_ANYWHERE:
            hit(node, f"{node.attr} は pc で使わない")
        elif isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Name) and f.id == "open":
                mode = _open_mode(node)
                if filename == "safe_fs.py":
                    if mode != "rb":
                        hit(node, f'safe_fs の open は "rb" だけ(今: {mode!r})')
                elif not write_ok:
                    hit(node, "open() は safe_fs.open_ro か sink を使う")
            elif isinstance(f, ast.Attribute):
                recv = _recv_name(f.value)
                base = f.value.id if isinstance(f.value, ast.Name) else ""
                via_sink = "sink" in recv.lower()
                if base == "os" and f.attr in OS_WRITE and not write_ok:
                    if not (read_ok and f.attr in OS_READ - {"open", "fdopen"}):
                        hit(node, f"os.{f.attr}")
                elif base == "os" and f.attr in OS_READ and not read_ok:
                    hit(node, f"os.{f.attr}")
                elif base in BANNED_MODULES and not write_ok:
                    hit(node, f"{base}.{f.attr}")
                elif base in ("io", "codecs") and f.attr == "open" and not write_ok:
                    hit(node, f"{base}.open")
                elif f.attr == "open" and not write_ok and any(
                        isinstance(a, ast.Constant) and isinstance(a.value, str)
                        and re.fullmatch(r"[rwabxt+]{1,4}", a.value) and set(a.value) & set("wax+")
                        for a in [*node.args, *[k.value for k in node.keywords if k.arg == "mode"]]):
                    hit(node, ".open() を書く形で開いている")
                elif f.attr in METHOD_WRITE and not write_ok and not via_sink:
                    hit(node, f".{f.attr}()")
                elif f.attr in METHOD_READ and not read_ok and not via_sink:
                    hit(node, f".{f.attr}()")
    return hits


def check_pc_package() -> list[str]:
    hits: list[str] = []
    for p in sorted(PC_DIR.glob("*.py")):
        hits += check_source(p.read_text(encoding="utf-8"), p.name)
    return hits
