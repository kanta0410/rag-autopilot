"""場所の決まり（DESIGN 7・9章）と、Windows でも落ちないファイル操作（retry_io）。"""
from __future__ import annotations

import fnmatch
import time
from pathlib import Path, PurePosixPath

from ragkit.safe_text import iter_files, within_root

RETRY_DELAYS = (0.2, 0.4, 0.8, 1.6, 3.2)


def retry_io(fn, tries: int = 5):
    """PermissionError / OSError（ファイルが掴まれている）を 0.2→3.2秒で待ち、tries 回までやり直す。"""
    last = None
    for i in range(max(1, tries)):
        try:
            return fn()
        except PermissionError as e:  # Windows: 他のプロセスがファイルを掴んでいる
            last = e
            if i + 1 >= tries:
                break
            time.sleep(RETRY_DELAYS[min(i, len(RETRY_DELAYS) - 1)])
    raise last  # type: ignore[misc]


class Paths:
    """リポジトリの根から、各ファイルの場所を決める。作るのはフォルダだけ（ensure）。"""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.ap = self.root / ".autopilot"
        self.done_dir = self.ap / "done"
        self.state_file = self.ap / "state.json"
        self.events_file = self.ap / "events.jsonl"
        self.calls_file = self.ap / "calls.jsonl"
        self.lock_file = self.ap / "lock"
        self.pid_file = self.ap / "lock.pid"
        self.stop_file = self.ap / "STOP"
        self.plan_file = self.ap / "plan.json"
        self.excluded_file = self.ap / "excluded.json"
        self.extract_dir = self.ap / "extract"
        self.manifest_file = self.ap / "manifest.json"
        self.profiles_dir = self.ap / "profiles"
        self.corpus_profile_file = self.ap / "corpus_profile.json"
        self.config_file = self.root / "autopilot.yaml"
        self.example_config_file = self.root / "autopilot.example.yaml"
        self.domain_dir = self.root / "domain"
        self.runtime_file = self.domain_dir / "runtime.yaml"
        self.eval_dir = self.root / "eval"
        self.work_dir = self.root / "work"

    def docs_dir(self, config: dict) -> Path:
        p = Path(config.get("docs_dir", "data/docs"))
        return p if p.is_absolute() else self.root / p

    def done_file(self, stage: str) -> Path:
        return self.done_dir / f"{stage}.json"

    def ensure(self) -> None:
        for d in (self.ap, self.done_dir, self.domain_dir, self.work_dir):
            d.mkdir(parents=True, exist_ok=True)


DOC_EXTS = (".pdf", ".md", ".markdown", ".txt")


def is_denied(rel_path: str, deny_globs: list[str]) -> bool:
    """秘密らしい名前か。ファイルは開かず、名前だけで判定する（大文字小文字は区別しない）。"""
    rel = PurePosixPath(str(rel_path).replace("\\", "/"))
    parts = [x.lower() for x in rel.parts]
    full = rel.as_posix().lower()
    for g in deny_globs:
        g = g.replace("\\", "/").lower()
        if g.endswith("/**"):
            if g[:-3] in parts[:-1] or fnmatch.fnmatch(full, g[:-3] + "/*"):
                return True
        elif fnmatch.fnmatch(parts[-1], g) or fnmatch.fnmatch(full, g):
            return True
    return False


def scan_docs(docs_dir, deny_globs: list[str]) -> tuple[list[Path], list[Path]]:
    """(読む資料, 秘密らしくて外したファイル)。中身は開かない。"""
    root = Path(docs_dir)
    keep: list[Path] = []
    drop: list[Path] = []
    if not root.is_dir():
        return keep, drop
    real = root.resolve()
    for p in sorted(iter_files(root), key=lambda x: x.as_posix()):
        try:
            rel = p.relative_to(root).as_posix()
            is_file = p.is_file()
        except (OSError, ValueError):
            continue
        if not is_file:
            continue
        if is_denied(rel, deny_globs):
            drop.append(p)
        elif not within_root(real, p):
            drop.append(p)
        elif p.suffix.lower() in DOC_EXTS:
            keep.append(p)
    return keep, drop
