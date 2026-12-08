"""KB と 作業 の外には 1 バイトも書かない(設計 3.1 の 2・6章 test_pc_sink)。"""
from __future__ import annotations

import pytest

from make_pc_home import make_pc_home, snapshot

from autopilot.pc.sink import Sink, SinkError, safe_name


def test_sink_writes_only_inside_roots(tmp_path):
    r = make_pc_home(tmp_path / "pc")
    before = snapshot(tmp_path)
    kb, work = tmp_path / "out" / "my-kb", tmp_path / "out" / "work"
    s = Sink(kb, work)
    s.write_text("cards/20260412-0001 見積 (最終).md", "# 見積\n")
    s.write_text(work / "抜き出し" / "a b.txt", "本文")
    s.append_text(work / "log.jsonl", "{}\n")
    s.append_text(work / "log.jsonl", "{}\n")
    s.write_bytes(kb / "_meta" / "run.json", b"{}")
    s.mkdir(work / "db")
    for bad in [r["documents"] / "x.md", r["home"] / "my-kb" / "x.md", tmp_path / "out" / "x.md",
                kb.parent / "work2" / "x"]:
        with pytest.raises(SinkError):
            s.write_text(bad, "z")
    after = snapshot(tmp_path)
    new = {k for k in after if k not in before and k != "__dirs__"}
    assert all(k.replace("\\", "/").startswith(("out/my-kb/", "out/work/")) for k in new), new
    assert {k: v for k, v in after.items() if k in before and k != "__dirs__"} == \
           {k: v for k, v in before.items() if k != "__dirs__"}
    assert s.read_text(work / "log.jsonl") == "{}\n{}\n"


def test_sink_remove_and_rmtree_stay_inside(tmp_path):
    kb = tmp_path / "kb"
    s = Sink(kb)
    s.write_text("a/b.md", "x")
    s.remove("a/b.md")
    assert not (kb / "a" / "b.md").exists()
    with pytest.raises(SinkError):
        s.rmtree(kb)
    with pytest.raises(SinkError):
        s.remove(tmp_path / "other.txt")
    s.rmtree(kb, allow_root=True)
    assert not kb.exists()


def test_sink_needs_absolute_root():
    with pytest.raises(SinkError):
        Sink("relative/dir")


@pytest.mark.parametrize("raw,ok", [
    ('見積 "最終" <v2>?.md', '見積 _最終_ _v2__.md'),
    ("a/b\\c:d*e|f", "a_b_c_d_e_f"),
    ("CON", "_CON"),
    ("nul.txt", "_nul.txt"),
    ("末尾の点. . ", "末尾の点"),
    ("", "untitled"),
    ("全角　空白", "全角　空白"),
])
def test_safe_name(raw, ok):
    assert safe_name(raw) == ok


def test_safe_name_max_len():
    assert len(safe_name("あ" * 200, max_len=60)) == 60
