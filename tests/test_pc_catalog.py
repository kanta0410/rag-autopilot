"""目録(catalog)のテスト(設計 3.4)。作りものの家だけを歩く。"""
from __future__ import annotations

import contextlib
import os
import sqlite3
import time
from pathlib import Path

import pytest

from make_pc_home import make_bulk, make_pc_home, snapshot, write_text
from pc_ast_rules import check_pc_package

from autopilot.pc import catalog, safe_fs
from autopilot.pc.sink import Sink, SinkError


def fake_class(name: str):
    low = name.lower()
    if "id_rsa" in low or ".env" in low:
        return ("exclude", "secret_name")
    return ("read", None)


@pytest.fixture
def env(tmp_path):
    home = make_pc_home(tmp_path / "pc")
    work = tmp_path / "work"
    sink = Sink(work)
    return home, sink, work / "catalog.db"


def _rows(db, sql, args=()):
    with contextlib.closing(sqlite3.connect(str(db))) as c:
        return c.execute(sql, args).fetchall()


def test_build_is_read_only(env):
    home, sink, db = env
    before = snapshot(home["base"])
    n_open = len(safe_fs.OPEN_LOG)
    r = catalog.build_catalog(sink, db, [("home", home["home"])], file_class=fake_class)
    assert snapshot(home["base"]) == before
    assert len(safe_fs.OPEN_LOG) == n_open
    assert r["n_files"] > 0 and r["n_folders"] > 0
    assert set(r) >= {"n_files", "n_folders", "n_excluded", "by_class", "by_root", "sec"}
    assert r["by_root"]["home"] == r["n_files"]


def test_excluded_not_in_files_but_counted(env):
    home, sink, db = env
    r = catalog.build_catalog(sink, db, [("home", home["home"])], file_class=fake_class)
    names = {x[0] for x in _rows(db, "SELECT name FROM files")}
    assert "id_rsa" not in names and ".env" not in names
    assert r["n_excluded"] >= 2
    c = catalog.counts(db)
    assert sum(v for k, v in c.items() if k.startswith("exclude")) == r["n_excluded"]


def test_default_class_reads_everything(env):
    home, sink, db = env
    r = catalog.build_catalog(sink, db, [("home", home["home"])])
    assert r["n_excluded"] == 0
    assert r["by_class"] == {"read": r["n_files"]}


def test_japanese_space_and_long_paths(env):
    home, sink, db = env
    catalog.build_catalog(sink, db, [("home", home["home"])], file_class=fake_class)
    paths = [x[0] for x in _rows(db, "SELECT path FROM files")]
    assert any("見積 (最終).docx" in p for p in paths)
    assert any("全角 スペース　フォルダ" in p for p in paths)
    assert any(len(p) > 260 for p in paths)
    row = _rows(db, "SELECT ext, size, cloud_only FROM files WHERE name = ?", ("見積 (最終).docx",))[0]
    assert row[0] in (".docx", "docx") and row[1] > 0 and row[2] == 0


def test_rebuild_replaces(env):
    home, sink, db = env
    r1 = catalog.build_catalog(sink, db, [("home", home["home"])], file_class=fake_class)
    r2 = catalog.build_catalog(sink, db, [("home", home["home"])], file_class=fake_class)
    assert r1["n_files"] == r2["n_files"]
    assert _rows(db, "SELECT count(*) FROM files")[0][0] == r2["n_files"]
    assert dict(_rows(db, "SELECT k, v FROM meta"))["roots"]


def test_top_folders(env):
    home, sink, db = env
    catalog.build_catalog(sink, db, [("home", home["home"])], file_class=fake_class)
    top = catalog.top_folders(db, 3)
    assert 0 < len(top) <= 3
    assert [n for _, n in top] == sorted((n for _, n in top), reverse=True)


def test_skip_dir_not_entered(env):
    home, sink, db = env
    r = catalog.build_catalog(sink, db, [("home", home["home"])], file_class=fake_class,
                              skip_dir=lambda p: p.name == "AppData" and p.parent.name == "testuser")
    base = str(home["home"])
    assert not any("AppData" in x[0][len(base):] for x in _rows(db, "SELECT path FROM files"))
    assert r["n_files"] > 0


def test_verify_detects_change(env):
    home, sink, db = env
    catalog.build_catalog(sink, db, [("home", home["home"])], file_class=fake_class)
    v0 = catalog.verify(sink, db, file_class=fake_class)
    assert v0["changed"] == [] and v0["removed"] == [] and v0["added"] == []
    assert v0["n_checked"] > 0

    a = home["good"]["txt"]
    b = home["good"]["md"]
    write_text(a, "書き換えた内容 " * 50)
    os.utime(a, ns=(1_000_000_000, 1_000_000_000))
    os.unlink(b)
    new = write_text(home["documents"] / "新しい.md", "new")
    write_text(home["documents"] / "app" / "id_rsa", "x")   # exclude は added に数えない
    v = catalog.verify(sink, db, file_class=fake_class)
    assert v["changed"] == [str(a)]
    assert v["removed"] == [str(b)]
    assert v["added"] == [str(new)]
    v2 = catalog.verify(sink, db, rewalk=False, file_class=fake_class)
    assert v2["added"] == []


def test_10k_under_60s(tmp_path):
    bulk = make_bulk(tmp_path / "bulk", 10_000)
    sink = Sink(tmp_path / "work")
    t = time.time()
    r = catalog.build_catalog(sink, tmp_path / "work" / "c.db", [("bulk", bulk)])
    sec = time.time() - t
    print(f"10k build sec={sec:.2f}")
    assert r["n_files"] == 10_000
    assert sec < 60


def test_db_outside_roots_refused(env, tmp_path):
    home, sink, _ = env
    with pytest.raises(SinkError):
        catalog.build_catalog(sink, tmp_path / "elsewhere" / "c.db", [("home", home["home"])])
    with pytest.raises(SinkError):
        catalog.verify(sink, tmp_path / "elsewhere" / "c.db")


def test_ast_clean():
    hits = [h for h in check_pc_package() if h.startswith("catalog.py")]
    assert hits == [], hits


# ---- 監査の残り: 前後の比べに属性も入れる(大きさと日時が同じでも、変わったと分かる)
def _fake_attrs(monkeypatch, size, attrs):
    real = safe_fs._file_attributes
    monkeypatch.setattr(safe_fs, "_file_attributes", lambda st: attrs if st.st_size == size else real(st))


@pytest.mark.parametrize("before,after", [
    (0x20, 0x20 | 0x1),          # 読み取り専用になった
    (0x20, 0x20 | 0x2),          # 隠しになった
    (0x20, 0x20 | 0x4),          # システムになった
    (0x400000, 0x20),            # クラウドだけの物がダウンロードされた
    (0x1000, 0x20),              # オフラインの物が手元に来た
])
def test_verify_detects_attribute_change(tmp_path, monkeypatch, before, after):
    target = write_text(tmp_path / "pc" / "a.md", "x" * 321)
    write_text(tmp_path / "pc" / "b.md", "y" * 100)
    sink = Sink(tmp_path / "work")
    db = tmp_path / "work" / "c.db"
    _fake_attrs(monkeypatch, 321, before)
    catalog.build_catalog(sink, db, [("pc", tmp_path / "pc")])
    assert catalog.verify(sink, db)["changed"] == []
    _fake_attrs(monkeypatch, 321, after)
    v = catalog.verify(sink, db)
    assert v["changed"] == [str(target)] and v["removed"] == [] and v["added"] == []


@pytest.mark.parametrize("before,after", [
    (0x20, 0x80),                # アーカイブの印(控えのソフトが勝手に変える)
    (0x20, 0x20 | 0x2000),       # 検索の索引の印
    (0x20 | 0x40000, 0x20),      # 一覧のときにしか出ない印(歩くときと 1 件の stat で違う)
])
def test_verify_ignores_noisy_attributes(tmp_path, monkeypatch, before, after):
    write_text(tmp_path / "pc" / "a.md", "x" * 321)
    sink = Sink(tmp_path / "work")
    db = tmp_path / "work" / "c.db"
    _fake_attrs(monkeypatch, 321, before)
    catalog.build_catalog(sink, db, [("pc", tmp_path / "pc")])
    _fake_attrs(monkeypatch, 321, after)
    assert catalog.verify(sink, db)["changed"] == []
