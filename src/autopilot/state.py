"""状態の保存と再開（DESIGN 9章）: state.json の原子的な書き込み・done マーカー・鍵・STOP の合図。"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import time
import uuid
from pathlib import Path

from autopilot.paths import Paths, retry_io, scan_docs

STAGE_NAMES = ("S0", "S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8")

# 段ごとに「その段の結果を変える設定」。段の入力のハッシュは、前の段のハッシュ + 資料 + この設定で決まる（連鎖）。
# 前の段が変われば後ろは全部変わるので、「その段から後ろがやり直し」になる。
STAGE_CONFIG_KEYS: dict[str, list[str]] = {
    "S0": ["consent", "preflight", "safety", "docs_dir"],
    "S1": ["safety", "docs_dir"],
    "S2": ["models.profiler", "models.relation", "models.synthesizer", "models.domain_critic"],
    "S3": ["questions", "models.question_writer", "models.question_solver", "models.judge"],
    "S4": ["chunking", "models.chunk_planner"],
    "S5": ["models.answerer"],
    "S6": ["eval", "runtime"],
    "S7": ["cycle", "models.improver", "models.doctor"],
    "S8": ["models.auditor"],
}


def atomic_write_text(path, text: str) -> None:
    """一時ファイルに書いてから置き換える。途中で切れても前のファイルは壊れない。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        retry_io(lambda: os.replace(tmp, path))
    finally:
        if tmp.exists():
            with contextlib.suppress(OSError):
                tmp.unlink()


def atomic_write_json(path, obj) -> None:
    atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))  # 先に文字にする（変換の失敗で前の物を壊さない）


def read_json(path, default=None):
    p = Path(path)
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8"))


class State:
    """`.autopilot/state.json`。{run_id, stage, status, cycle_no, cycle_phase, best_commit, band, updated_at}"""

    FIELDS = ("run_id", "stage", "status", "cycle_no", "cycle_phase", "best_commit", "band", "updated_at")

    def __init__(self, path):
        self.path = Path(path)

    def read(self) -> dict:
        d = read_json(self.path, None)
        if not isinstance(d, dict):
            d = {}
        return {k: d.get(k) for k in self.FIELDS} | {k: v for k, v in d.items() if k not in self.FIELDS}

    def update(self, **fields) -> dict:
        d = self.read()
        d.update(fields)
        d["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        atomic_write_json(self.path, d)
        return d


# ---- done マーカーと入力のハッシュ ----
def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _dig(config: dict, dotted: str):
    cur = config
    for k in dotted.split("."):
        if not isinstance(cur, dict) or k not in cur:
            return None
        cur = cur[k]
    return cur


def docs_digest(paths: Paths, config: dict) -> str:
    """資料の中身の要約（秘密らしい名前のファイルは開かない・数えない）。"""
    keep, _ = scan_docs(paths.docs_dir(config), config.get("safety", {}).get("deny_globs", []))
    root = paths.docs_dir(config)
    h = hashlib.sha256()
    for p in keep:
        h.update(p.relative_to(root).as_posix().encode("utf-8"))
        h.update(b"\0")
        h.update(_sha(p.read_bytes()).encode())
        h.update(b"\0")
    return h.hexdigest()


def stage_hashes(paths: Paths, config: dict, stages=STAGE_NAMES) -> dict[str, str]:
    dd = docs_digest(paths, config)
    prev = ""
    out: dict[str, str] = {}
    for s in stages:
        cfg_part = {k: _dig(config, k) for k in STAGE_CONFIG_KEYS.get(s, [])}
        blob = json.dumps({"prev": prev, "stage": s, "docs": dd if s != "S0" else "", "cfg": cfg_part},
                          sort_keys=True, ensure_ascii=False)
        prev = _sha(blob.encode("utf-8"))
        out[s] = prev
    return out


def mark_done(paths: Paths, stage: str, input_hash: str, outputs: dict | None = None) -> None:
    atomic_write_json(paths.done_file(stage), {"stage": stage, "input_hash": input_hash,
                                              "outputs": outputs or {}, "time": time.strftime("%Y-%m-%dT%H:%M:%S")})


def is_done(paths: Paths, stage: str, input_hash: str) -> bool:
    d = read_json(paths.done_file(stage), None)
    return isinstance(d, dict) and d.get("input_hash") == input_hash


def clear_done(paths: Paths, stages) -> None:
    for s in stages:
        f = paths.done_file(s)
        if f.exists():
            retry_io(f.unlink)


def first_pending(paths: Paths, hashes: dict[str, str], order=None) -> str | None:
    """done が無い（または入力のハッシュが違う）最初の段。全部済みなら None。"""
    for s in (order or list(hashes)):
        if not is_done(paths, s, hashes[s]):
            return s
    return None


# ---- 二重起動の鍵（OS のファイルロック。PID は表示用） ----
class ProcessLock:
    def __init__(self, lock_path, pid_path=None):
        self.lock_path = Path(lock_path)
        self.pid_path = Path(pid_path) if pid_path else self.lock_path.with_name(self.lock_path.name + ".pid")
        self._fd: int | None = None

    def acquire(self) -> bool:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.lock_path), os.O_RDWR | os.O_CREAT)
        try:
            if os.name == "nt":
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return False
        self._fd = fd
        with contextlib.suppress(OSError):
            self.pid_path.write_text(str(os.getpid()), encoding="utf-8")
        return True

    def holder_pid(self) -> int | None:
        """表示用。握っているとは限らない（古い値が残ることがある）。"""
        try:
            return int(self.pid_path.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return None

    def release(self) -> None:
        if self._fd is None:
            return
        fd, self._fd = self._fd, None
        with contextlib.suppress(OSError):
            if os.name == "nt":
                import msvcrt
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            os.close(fd)

    def __enter__(self):
        if not self.acquire():
            raise RuntimeError("別の ap が動いています")
        return self

    def __exit__(self, *a):
        self.release()


# ---- STOP の合図 ----
def request_stop(paths: Paths) -> None:
    paths.ap.mkdir(parents=True, exist_ok=True)
    paths.stop_file.write_text(time.strftime("%Y-%m-%dT%H:%M:%S"), encoding="utf-8")


def stop_requested(paths: Paths) -> bool:
    return paths.stop_file.exists()


def clear_stop(paths: Paths) -> None:
    if paths.stop_file.exists():
        retry_io(paths.stop_file.unlink)
