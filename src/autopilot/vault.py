"""保管庫（DESIGN 6章・13章）: held-out の質問・点をリポジトリの外に置く。

場所は `~/.rag-autopilot/vaults/<乱数 32桁>/`。場所を知るのは指揮のプロセスだけ。
子プロセスの環境変数には入れない（このモジュールは環境変数を一切設定しない）。
"""
from __future__ import annotations

import json
import secrets
from pathlib import Path

from autopilot.paths import retry_io  # noqa: F401  (契約: retry_io は vault からも読める)

ALLOWED_CALLERS = ("evalrun", "final_report")
_VAULTS_ROOT: Path | None = None   # テスト用の差し替え口。None なら ~/.rag-autopilot/vaults
_ACTIVE: Path | None = None
MIN_FRAGMENT = 12


def vaults_root() -> Path:
    return _VAULTS_ROOT if _VAULTS_ROOT is not None else Path.home() / ".rag-autopilot" / "vaults"


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def init_vault(repo_root) -> Path:
    """乱数 32桁の名前で作る。リポジトリの中なら拒否。置き場の控えは保管庫の側（repo_ref.txt）に持つ。"""
    global _ACTIVE
    repo = Path(repo_root).resolve()
    base = vaults_root()
    if _inside(base, repo):
        raise ValueError("保管庫はリポジトリの外に置いてください")
    base.mkdir(parents=True, exist_ok=True)
    for _ in range(5):
        d = base / secrets.token_hex(16)
        if not d.exists():
            break
    d.mkdir(parents=True)
    (d / "repo_ref.txt").write_text(str(repo), encoding="utf-8", newline="\n")
    _ACTIVE = d
    return d


def find_vault(repo_root) -> Path | None:
    """再開のとき: 控え（repo_ref.txt）から、このリポジトリの保管庫を探す。"""
    repo = str(Path(repo_root).resolve())
    base = vaults_root()
    if not base.is_dir():
        return None
    for d in sorted(base.iterdir()):
        ref = d / "repo_ref.txt"
        if ref.is_file() and ref.read_text(encoding="utf-8").strip() == repo:
            return d
    return None


def use_vault(path) -> Path:
    global _ACTIVE
    _ACTIVE = Path(path)
    return _ACTIVE


def active_vault() -> Path:
    if _ACTIVE is None:
        raise RuntimeError("保管庫が選ばれていません（init_vault か use_vault が先）")
    return _ACTIVE


def _write_lines(path: Path, rows: list[dict], mode: str = "w") -> None:
    with open(path, mode, encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def _read_lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def put_heldout(rows: list[dict]) -> None:
    """held-out を保管庫へ。カナリア（資料に無い合い言葉 3つ）も作る。"""
    d = active_vault()
    _write_lines(d / "heldout.jsonl", rows)
    canary = d / "canary.txt"
    if not canary.exists():
        canary.write_text("\n".join(f"canary-{secrets.token_hex(8)}-{secrets.token_hex(4)}" for _ in range(3)) + "\n",
                          encoding="utf-8", newline="\n")


def load_heldout(caller: str) -> list[dict]:
    """caller が evalrun・final_report 以外なら例外（改善役などに渡さない）。"""
    if caller not in ALLOWED_CALLERS:
        raise PermissionError(f"held-out を読めるのは {', '.join(ALLOWED_CALLERS)} だけ: {caller!r}")
    return _read_lines(active_vault() / "heldout.jsonl")


def append_score(row: dict) -> None:
    """held-out の点。ここにだけ書く（人が読むレポートには率と件数と区間だけ）。"""
    _write_lines(active_vault() / "heldout_scores.jsonl", [row], mode="a")


def _strings(rows: list[dict]) -> list[str]:
    out: list[str] = []
    for r in rows:
        for key in ("q", "answer"):
            if isinstance(r.get(key), str):
                out.append(r[key])
        for g in r.get("gold", []) or []:
            if isinstance(g, dict) and isinstance(g.get("quote"), str):
                out.append(g["quote"])
    return out


def leak_needles() -> list[str]:
    """見張りに使う文字列: 12字以上の断片（質問・答え・写し）・質問 ID・保管庫のパス・カナリア。"""
    d = active_vault()
    rows = _read_lines(d / "heldout.jsonl")
    needles = [s for s in _strings(rows) if len(s) >= MIN_FRAGMENT]
    needles += [str(r["id"]) for r in rows if r.get("id")]
    needles += [str(d), d.name]
    canary = d / "canary.txt"
    if canary.exists():
        needles += [x for x in canary.read_text(encoding="utf-8").splitlines() if x.strip()]
    seen: set[str] = set()
    return [n for n in needles if not (n in seen or seen.add(n))]


def find_leaks(text: str) -> list[str]:
    """text に held-out の断片（12字以上の一致）・ID・パス・カナリアがあれば、その一覧。"""
    d = active_vault()
    rows = _read_lines(d / "heldout.jsonl")
    hits: list[str] = []
    for n in leak_needles():
        if n in text:
            hits.append(n)
    for s in _strings(rows):
        if len(s) < MIN_FRAGMENT:
            continue
        for i in range(0, len(s) - MIN_FRAGMENT + 1):
            frag = s[i:i + MIN_FRAGMENT]
            if frag in text and frag not in hits:
                hits.append(frag)
                break
    return hits
