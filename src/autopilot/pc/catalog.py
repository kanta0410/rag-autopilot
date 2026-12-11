"""目録(設計 3.4)。歩いて、名前・大きさ・日時だけを SQLite に入れる。中身は開かない。

- 歩くのは safe_fs.walk だけ。DB のパスは必ず sink.path を通す(根の外なら SinkError)。
- file_class(name) -> (cls, reason)。cls == "exclude" は行に入れず、counts に数だけ残す。
- 作り直しは同じ DB の表を入れ直す(ファイルは消さない)。
"""
from __future__ import annotations

import contextlib
import json
import sqlite3
import time
from pathlib import Path
from typing import Callable

from . import safe_fs

_SCHEMA = """
CREATE TABLE files(path TEXT PRIMARY KEY, root TEXT, folder TEXT, name TEXT, ext TEXT, size INT,
                   mtime_ns INT, attrs INT, cloud_only INT, cls TEXT, reason TEXT);
CREATE TABLE folders(path TEXT PRIMARY KEY, root TEXT, n_files INT, bytes INT);
CREATE TABLE counts(kind TEXT PRIMARY KEY, n INT);
CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);
"""
_DROP = ("files_fts", "files", "folders", "counts", "meta")


# 前後で比べる属性: 読み取り専用・隠し・システム・オフライン・クラウドだけ(開いてダウンロードされると消える)。
# アーカイブや索引の印は、ほかのソフトが勝手に変えるので比べない。RECALL_ON_OPEN は歩くときにしか出ないので比べない。
VERIFY_ATTRS = (0x1 | 0x2 | 0x4 | safe_fs.FILE_ATTRIBUTE_OFFLINE
                | safe_fs.FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS)


def _default_class(name: str):
    return ("read", None)


def build_catalog(sink, db_path, roots: list[tuple[str, Path]], skip_dir=None, file_class=None,
                  no_read=None) -> dict:
    """no_read(ファイルのパス) が True の物は、目録に入れて「クラウドだけ」の印を付ける(中身は読まれない)。"""
    t0 = time.time()
    file_class = file_class or _default_class
    dbp = sink.path(db_path)
    sink.mkdir(dbp.parent)
    excluded: dict[str, int] = {}
    batch: list[tuple] = []
    with contextlib.closing(sqlite3.connect(str(dbp))) as con:
        with con:
            for t in _DROP:
                con.execute(f"DROP TABLE IF EXISTS {t}")
            con.executescript(_SCHEMA)
            for label, root in roots:
                for fi in safe_fs.walk(Path(root), skip_dir=skip_dir):
                    cls, reason = file_class(fi.path.name)
                    if cls == "exclude":
                        k = f"exclude:{reason or 'unknown'}"
                        excluded[k] = excluded.get(k, 0) + 1
                        continue
                    batch.append((str(fi.path), label, str(fi.path.parent), fi.path.name, fi.path.suffix.lower(),
                                  fi.size, fi.mtime_ns, fi.attrs,
                                  int(fi.cloud_only or bool(no_read and no_read(fi.path))), cls, reason))
                    if len(batch) >= 5000:
                        _insert(con, batch)
                        batch = []
            _insert(con, batch)
            con.execute("INSERT INTO folders SELECT folder, min(root), count(*), sum(size) FROM files GROUP BY folder")
            con.executemany("INSERT INTO counts VALUES(?,?)", sorted(excluded.items()))
            con.execute("INSERT INTO meta VALUES('built_at', ?)", (time.strftime("%Y-%m-%dT%H:%M:%S"),))
            con.execute("INSERT INTO meta VALUES('roots', ?)",
                        (json.dumps([[l, str(r)] for l, r in roots], ensure_ascii=False),))
            try:
                con.execute("CREATE VIRTUAL TABLE files_fts USING fts5(name, content='files', "
                            "content_rowid='rowid', tokenize='trigram')")
                con.execute("INSERT INTO files_fts(rowid, name) SELECT rowid, name FROM files")
            except sqlite3.OperationalError:
                pass   # trigram が無い SQLite は FTS なしで進む
        n_files = con.execute("SELECT count(*) FROM files").fetchone()[0]
        n_folders = con.execute("SELECT count(*) FROM folders").fetchone()[0]
        by_class = dict(con.execute("SELECT cls, count(*) FROM files GROUP BY cls").fetchall())
        by_root = dict(con.execute("SELECT root, count(*) FROM files GROUP BY root").fetchall())
    return {"n_files": n_files, "n_folders": n_folders, "n_excluded": sum(excluded.values()),
            "by_class": by_class, "by_root": by_root, "sec": round(time.time() - t0, 3)}


def _insert(con, rows) -> None:
    if rows:
        con.executemany("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?,?,?,?,?,?)", rows)


def verify(sink, db_path, rewalk: bool = True, skip_dir=None, file_class=None) -> dict:
    dbp = sink.path(db_path)
    file_class = file_class or _default_class
    with contextlib.closing(sqlite3.connect(str(dbp))) as con:
        rows = con.execute("SELECT path, size, mtime_ns, attrs FROM files").fetchall()
        roots_json = con.execute("SELECT v FROM meta WHERE k='roots'").fetchone()
    changed, removed = [], []
    for path, size, mtime_ns, attrs in rows:
        try:
            fi = safe_fs.stat(path)
        except OSError:
            removed.append(path)
            continue
        if fi.size != size or fi.mtime_ns != mtime_ns or (fi.attrs ^ attrs) & VERIFY_ATTRS:
            changed.append(path)
    added: list[str] = []
    if rewalk and roots_json:
        known = {r[0] for r in rows}
        for _label, root in json.loads(roots_json[0]):
            for fi in safe_fs.walk(Path(root), skip_dir=skip_dir):
                p = str(fi.path)
                if p in known:
                    continue
                if file_class(fi.path.name)[0] == "exclude":
                    continue
                added.append(p)
                known.add(p)
    return {"n_checked": len(rows), "changed": changed, "removed": removed, "added": added}


def _ro(db_path):
    return sqlite3.connect(Path(db_path).absolute().as_uri() + "?mode=ro", uri=True)


def top_folders(db_path, n: int = 20) -> list[tuple[str, int]]:
    with contextlib.closing(_ro(db_path)) as con:
        return [(p, int(c)) for p, c in
                con.execute("SELECT path, n_files FROM folders ORDER BY n_files DESC, path LIMIT ?", (n,))]


def counts(db_path) -> dict:
    with contextlib.closing(_ro(db_path)) as con:
        return {k: int(v) for k, v in con.execute("SELECT kind, n FROM counts")}
