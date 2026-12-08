"""読むだけを、コードで強制する(設計 3.1)。本物の PC は使わない(作りものの家だけ)。"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from make_pc_home import make_pc_home, snapshot
from pc_ast_rules import check_pc_package, check_source

from autopilot.pc import safe_fs
from autopilot.pc.sink import Sink, SinkError


# ---- 1. 読む口は 1つ
def test_only_safe_fs_opens():
    hits = [h for h in check_pc_package() if "open" in h or ".read_" in h or "scandir" in h or "walk" in h
            or "listdir" in h or "glob" in h or "iterdir" in h]
    assert hits == [], hits


def test_ast_rules_catch_bad_code():
    bad = (
        "import os, shutil\n"
        "from pathlib import Path\n"
        "def f(p):\n"
        "    open(p, 'w').write('x')\n"
        "    open(p)\n"
        "    os.remove(p)\n"
        "    os.utime(p)\n"
        "    os.replace(p, p)\n"
        "    shutil.rmtree(p)\n"
        "    Path(p).write_text('x')\n"
        "    Path(p).touch()\n"
        "    Path(p).read_text()\n"
        "    os.scandir(p)\n"
        "    pool.spawn_agent('x')\n"
    )
    hits = check_source(bad, "evil.py")
    for needle in ["import shutil", "open()", "os.remove", "os.utime", "os.replace", "shutil.rmtree",
                   ".write_text()", ".touch()", ".read_text()", "os.scandir", "spawn_agent"]:
        assert any(needle in h for h in hits), (needle, hits)
    ok = "def f(sink, s):\n    sink.write_text('a', 'b')\n    self_sink = sink\n    s.replace('a', 'b')\n"
    assert check_source(ok, "good.py") == []
    assert any('"rb"' in h for h in check_source("open('x', 'r')\n", "safe_fs.py"))


# ---- 2. 書く口は 1つ
def test_sink_refuses_outside(tmp_path):
    kb, work = tmp_path / "kb", tmp_path / "work"
    s = Sink(kb, work)
    s.write_text("a/b.md", "x")
    s.write_text(work / "c.txt", "y")
    for bad in ["../outside.txt", "a/../../outside.txt", str(tmp_path / "outside.txt"), str(tmp_path)]:
        with pytest.raises(SinkError):
            s.write_text(bad, "z")
    assert not (tmp_path / "outside.txt").exists()


@pytest.mark.skipif(os.name != "nt", reason="ジャンクションは Windows")
def test_sink_refuses_junction(tmp_path):
    import _winapi
    out = tmp_path / "outside"
    out.mkdir()
    kb = tmp_path / "kb"
    s = Sink(kb)
    _winapi.CreateJunction(str(out), str(kb / "j"))
    with pytest.raises(SinkError):
        s.write_text("j/evil.txt", "z")
    assert list(out.iterdir()) == []


# ---- 3. 禁止の検査
def test_no_write_calls_in_pc():
    assert check_pc_package() == []


# ---- 4. LLM に道具なし
def test_pc_never_spawns_agent():
    hits = [h for h in check_pc_package() if "spawn_agent" in h or "subprocess" in h or "run_tree" in h]
    assert hits == [], hits


# ---- safe_fs の動き
def test_walk_and_read_do_not_change_home(tmp_path):
    r = make_pc_home(tmp_path / "pc")
    before = snapshot(r["base"])
    n = 0
    for info in safe_fs.walk(r["base"]):
        assert not info.is_link
        if info.path.suffix in (".md", ".txt", ".docx"):
            safe_fs.read_bytes(info.path, limit=64)
        n += 1
    assert n >= 30
    assert snapshot(r["base"]) == before


def test_walk_skip_dir_does_not_enter(tmp_path):
    r = make_pc_home(tmp_path / "pc")
    seen = [i.path.relative_to(r["home"])
            for i in safe_fs.walk(r["home"], skip_dir=lambda p: p.name in (".ssh", "AppData"))]
    assert not any(".ssh" in p.parts or "AppData" in p.parts for p in seen)
    assert any(p.name == "todo.txt" for p in seen)


def test_long_and_japanese_paths_readable(tmp_path):
    r = make_pc_home(tmp_path / "pc")
    long = r["good"]["long"]
    assert len(str(long)) > 260
    assert safe_fs.read_bytes(long).decode("utf-8").startswith("# 深い")
    assert safe_fs.stat(r["good"]["zenkaku_space"]).size > 0
    assert any(i.path.name == long.name for i in safe_fs.walk(r["documents"]))


def test_open_ro_refuses_cloud_only(tmp_path, monkeypatch):
    p = tmp_path / "雲.md"
    p.write_text("x", encoding="utf-8")
    monkeypatch.setattr(safe_fs, "_file_attributes", lambda st: safe_fs.FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS)
    safe_fs.OPEN_LOG.clear()
    assert safe_fs.stat(p).cloud_only
    with pytest.raises(safe_fs.CloudOnly):
        safe_fs.open_ro(p)
    assert safe_fs.OPEN_LOG == []


@pytest.mark.skipif(os.name != "nt", reason="ジャンクションは Windows")
def test_walk_does_not_follow_junction(tmp_path):
    import _winapi
    out = tmp_path / "outside"
    out.mkdir()
    (out / "secret.md").write_text("x", encoding="utf-8")
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.md").write_text("x", encoding="utf-8")
    _winapi.CreateJunction(str(out), str(root / "j"))
    names = [i.path.name for i in safe_fs.walk(root)]
    assert names == ["a.md"]


def test_ast_rules_catch_aliases_network_and_write_open():
    bad = ("import os as o\nfrom os import *\nimport socket\nimport urllib.request\n"
           "def f(p):\n    Path(p).open('w')\n    Path(p).open(mode='a')\n")
    hits = check_source(bad, "evil.py")
    for needle in ["as o", "import *", "socket", "urllib", ".open() を書く形"]:
        assert any(needle in h for h in hits), (needle, hits)
    assert check_source("def f(z):\n    z.open('word/document.xml')\n", "ok.py") == []
