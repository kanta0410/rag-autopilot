"""影の git（DESIGN 9章・13章）。利用者の git とは別に `.autopilot/shadow.git` を持ち、改善役が触る場所を commit / 戻す。

昨日の失敗への対策（rag-kit の improve_cycle.ps1）:
- 戻したあとに基準に無かったファイルが残る → 追う場所を自分で走査し、基準に無いファイルは（git で無視されていても）消す。
- 控えファイル・状態ファイルで「未コミット」扱いになる → 追う場所は明示した一覧だけ。`.autopilot/`・`work/`・DB・キャッシュは数えない。
- 利用者の `.gitignore` に左右される → 追加は `git update-index`（無視の設定を見ない）。`domain/domain.yaml` なども追える。
- 戻しが成功したかを目で見ない → 戻したあとに木のハッシュを照合し、違えば例外。
- Windows でファイルが掴まれている → 消す・書く・置き換えは `retry_io`（0.2→3.2秒・5回）。

リモートは付けない。ここのコードは利用者の git（`.git`）に触れない（`--git-dir` を毎回明示）。
"""
from __future__ import annotations

import difflib
import fnmatch
import hashlib
import os
import subprocess
import uuid
from pathlib import Path

from autopilot.paths import retry_io
from ragkit.safe_text import safe_rel

# 追わないもの（作り直せる物・DB・状態）
EXCLUDE_DIRS = {"__pycache__", ".pytest_cache", ".git", ".venv", "venv", "node_modules", ".mypy_cache", ".ruff_cache",
                ".autopilot"}
EXCLUDE_DIR_SUFFIXES = (".egg-info",)
EXCLUDE_FILE_SUFFIXES = (".pyc", ".pyo", ".db", ".db-journal", ".db-wal", ".db-shm", ".sqlite", ".sqlite3", ".tmp")
# 指揮が書く物（改善役の変更ではない）。追う場所の中にあっても数えない
EXCLUDE_REL = ("eval/quarantine.jsonl", "eval/cycles.jsonl", "eval/runs")

DEFAULT_TRACKED = ["src", "eval", "tests", "domain", "scripts", "pyproject.toml", "autopilot.yaml"]

IMPROVER_DENY_FILES = ("src/ragkit/llm.py", "src/ragkit/loader.py")
IMPROVER_YAMLS = ("domain/domain.yaml", "domain/chunking.yaml")


class RevertMismatch(RuntimeError):
    """戻したあとの木のハッシュが、残した commit と違う。run を止める。"""


def in_improver_scope(rel: str) -> bool:
    """改善役が触ってよい場所か（DESIGN S7）。`domain/runtime.yaml` は影の git が追うが、ここは False。"""
    rel = rel.replace("\\", "/")
    if rel.startswith("src/ragkit/"):
        return rel not in IMPROVER_DENY_FILES
    if rel in IMPROVER_YAMLS:
        return True
    parts = rel.split("/")
    if len(parts) == 2 and parts[0] == "tests":
        return fnmatch.fnmatch(parts[1], "test_*.py") and not fnmatch.fnmatch(parts[1], "test_ap_*.py")
    return False


def is_test_file(rel: str) -> bool:
    parts = rel.replace("\\", "/").split("/")
    return len(parts) >= 2 and parts[0] == "tests"


def blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


# ---- ファイル操作（テストで差し替える口。retry_io を必ず通す）
def _do_unlink(path: Path) -> None:
    try:
        os.chmod(path, 0o666)
    except OSError:
        pass
    os.unlink(path)


def _do_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _unlink(path: Path) -> None:
    retry_io(lambda: _do_unlink(path))


def _write(path: Path, data: bytes) -> None:
    retry_io(lambda: _do_write(path, data))


class ShadowGit:
    def __init__(self, root, tracked: list[str] | None = None):
        self.root = Path(root).resolve()
        self.tracked = [t.replace("\\", "/").strip("/") for t in (tracked or DEFAULT_TRACKED)]
        self.git_dir = self.root / ".autopilot" / "shadow.git"

    # ---- git の呼び出し（利用者の .git は見ない）
    def _git(self, *args: str, input: bytes | None = None, check: bool = True) -> bytes:
        cmd = ["git", "--git-dir", str(self.git_dir), "--work-tree", str(self.root),
               "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", "-c", "core.fsmonitor=false",
               "-c", "core.quotepath=off", "-c", "commit.gpgsign=false", "-c", f"core.hooksPath={os.devnull}",
               "-c", "user.name=autopilot", "-c", "user.email=autopilot@localhost", *args]
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        r = subprocess.run(cmd, input=input, capture_output=True, env=env, cwd=str(self.root))
        if check and r.returncode != 0:
            raise RuntimeError(f"git {args[0]} が失敗: {r.stderr.decode('utf-8', 'replace').strip()[:300]}")
        return r.stdout

    def exists(self) -> bool:
        return (self.git_dir / "HEAD").exists()

    def init(self) -> None:
        if self.exists():
            return
        self.git_dir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "--git-dir", str(self.git_dir), "init", "-q"], check=True, capture_output=True,
                       env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")})
        self._git("config", "core.autocrlf", "false")

    # ---- 走査（追う場所だけ）
    def _excluded_rel(self, rel: str) -> bool:
        return any(rel == e or rel.startswith(e + "/") for e in EXCLUDE_REL)

    def scan(self) -> dict[str, Path]:
        out: dict[str, Path] = {}
        for t in self.tracked:
            p = self.root / t
            if p.is_file():
                if not p.name.endswith(EXCLUDE_FILE_SUFFIXES) and not self._excluded_rel(t):
                    out[t] = p
            elif p.is_dir():
                for dp, dns, fns in os.walk(p):
                    dns[:] = sorted(d for d in dns if d not in EXCLUDE_DIRS and not d.endswith(EXCLUDE_DIR_SUFFIXES))
                    for fn in sorted(fns):
                        if fn.endswith(EXCLUDE_FILE_SUFFIXES):
                            continue
                        fp = Path(dp) / fn
                        rel = fp.relative_to(self.root).as_posix()
                        if not self._excluded_rel(rel):
                            out[rel] = fp
        return out

    def _read(self, p: Path) -> bytes:
        return retry_io(lambda: p.read_bytes())

    def _now_shas(self) -> dict[str, str]:
        return {rel: blob_sha(self._read(p)) for rel, p in self.scan().items()}

    def _ls_tree(self, commit: str) -> dict[str, str]:
        out = self._git("ls-tree", "-r", "-z", commit)
        res: dict[str, str] = {}
        for ent in out.split(b"\0"):
            if not ent:
                continue
            meta, _, path = ent.partition(b"\t")
            res[path.decode("utf-8")] = meta.split()[2].decode()
        return res

    @staticmethod
    def _hash_of(shas: dict[str, str]) -> str:
        h = hashlib.sha256()
        for rel in sorted(shas):
            h.update(rel.encode("utf-8") + b"\0" + shas[rel].encode() + b"\n")
        return h.hexdigest()

    # ---- 契約
    def head(self) -> str | None:
        r = self._git("rev-parse", "--verify", "-q", "HEAD", check=False).decode().strip()
        return r or None

    def tree_hash(self) -> str:
        return self._hash_of(self._now_shas())

    def commit_tree_hash(self, commit: str) -> str:
        return self._hash_of(self._ls_tree(commit))

    def commit(self, msg: str) -> str:
        files = self.scan()
        indexed = [x.decode("utf-8") for x in self._git("ls-files", "-z").split(b"\0") if x]
        stale = [x for x in indexed if x not in files]
        if stale:
            self._git("update-index", "--force-remove", "-z", "--stdin",
                      input=b"\0".join(s.encode("utf-8") for s in stale) + b"\0")
        if files:
            self._git("update-index", "--add", "-z", "--stdin",
                      input=b"\0".join(s.encode("utf-8") for s in sorted(files)) + b"\0")
        self._git("commit", "-q", "--allow-empty", "-m", msg)
        return self.head() or ""

    def revert_to(self, commit: str) -> None:
        want = self._ls_tree(commit)
        now = self.scan()
        for rel in sorted(set(now) - set(want)):           # 基準に無かったファイルは、無視されていても消す
            _unlink(safe_rel(self.root, rel))
        for rel, sha in want.items():
            p = safe_rel(self.root, rel)
            if rel in now and blob_sha(self._read(p)) == sha:
                continue
            _write(p, self._git("cat-file", "blob", sha))
        self._prune_empty_dirs()
        self._git("reset", "-q", "--mixed", commit)
        if self.tree_hash() != self.commit_tree_hash(commit):
            raise RevertMismatch("戻したあとの木のハッシュが、残した commit と違います")

    def _prune_empty_dirs(self) -> None:
        for t in self.tracked:
            p = self.root / t
            if not p.is_dir():
                continue
            for dp, dns, fns in os.walk(p, topdown=False):
                d = Path(dp)
                if d == p or d.name in EXCLUDE_DIRS or d.name.endswith(EXCLUDE_DIR_SUFFIXES):
                    continue
                try:
                    if not any(d.iterdir()):
                        d.rmdir()
                except OSError:
                    pass

    def diff_stat(self, base: str) -> dict:
        want = self._ls_tree(base)
        now = self.scan()
        files = sorted({r for r in now if want.get(r) != blob_sha(self._read(now[r]))} | (set(want) - set(now)))
        added_lines: dict[str, list[str]] = {}
        per_file: dict[str, dict] = {}
        total = 0
        for rel in files:
            old = self._git("cat-file", "blob", want[rel]).decode("utf-8", "replace").splitlines() if rel in want else []
            new = self._read(now[rel]).decode("utf-8", "replace").splitlines() if rel in now else []
            add, rem = 0, 0
            adds: list[str] = []
            for line in difflib.unified_diff(old, new, lineterm="", n=0):
                if line.startswith(("+++", "---", "@@")):
                    continue
                if line.startswith("+"):
                    add += 1
                    adds.append(line[1:])
                elif line.startswith("-"):
                    rem += 1
            if rel in now:
                added_lines[rel] = adds
            per_file[rel] = {"added": add, "removed": rem}
            total += add + rem
        return {"files": files, "changed_lines": total, "per_file": per_file, "added_lines": added_lines,
                "outside_scope": [f for f in files if not in_improver_scope(f)]}

    def show(self, commit: str, rel: str) -> str | None:
        sha = self._ls_tree(commit).get(rel)
        return None if sha is None else self._git("cat-file", "blob", sha).decode("utf-8", "replace")


# ---- 契約の関数（module の中で 1つの影の git を持つ）
_ACTIVE: ShadowGit | None = None


def init(root, tracked: list[str] | None = None) -> None:
    """影の git を（無ければ）作り、これを使う。再開のときは、あるものにつなぐだけ。"""
    global _ACTIVE
    _ACTIVE = ShadowGit(root, tracked)
    _ACTIVE.init()


def active() -> ShadowGit:
    if _ACTIVE is None:
        raise RuntimeError("影の git が未初期化です（shadow_git.init が先）")
    return _ACTIVE


def commit(msg: str) -> str:
    return active().commit(msg)


def revert_to(commit: str) -> None:
    active().revert_to(commit)


def tree_hash() -> str:
    return active().tree_hash()


def diff_stat(base: str) -> dict:
    return active().diff_stat(base)
