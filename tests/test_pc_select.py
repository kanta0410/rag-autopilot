"""候補の選び方と抜き出し(設計 3.2・3.4・3.5・6章)。作りものの家だけを使う。"""
from __future__ import annotations

import json
import sqlite3
import time

import pytest
from make_pc_home import BODY, make_docx, make_pc_home, make_pptx, make_xlsx, snapshot, write_bytes, write_text

from autopilot.pc import catalog, extract_pc, rules, safe_fs
from autopilot.pc.extract_pc import run_extract
from autopilot.pc.select import score, select_candidates
from autopilot.pc.sink import Sink

NOW = 2_000_000_000 * 10**9
YEAR = 365 * 24 * 3600 * 10**9
SCHEMA = """CREATE TABLE files(path TEXT PRIMARY KEY, root TEXT, folder TEXT, name TEXT, ext TEXT, size INT,
 mtime_ns INT, attrs INT, cloud_only INT, cls TEXT, reason TEXT);"""


def make_db(tmp_path, rows):
    db = tmp_path / "cat.db"
    con = sqlite3.connect(str(db))
    con.executescript(SCHEMA)
    for r in rows:
        d = dict(root="ドキュメント", folder="/a", ext=".md", size=5000, mtime_ns=NOW - YEAR // 2, attrs=0,
                 cloud_only=0, cls="read", reason=None)
        d.update(r)
        d.setdefault("name", d["path"].rsplit("/", 1)[-1])
        con.execute("INSERT INTO files VALUES(:path,:root,:folder,:name,:ext,:size,:mtime_ns,:attrs,:cloud_only,:cls,:reason)", d)
    con.commit()
    con.close()
    return db


def test_score_order_new_docx_over_old_pdf():
    new_docx = dict(ext=".docx", root="ドキュメント", mtime_ns=NOW - YEAR // 2)
    old_pdf = dict(ext=".pdf", root="ダウンロード", mtime_ns=NOW - 5 * YEAR)
    assert score(new_docx, NOW) == 3 + 2 + 2
    assert score(old_pdf, NOW) == 0 + 0 - 1
    assert score(dict(ext=".xlsx", root="デスクトップ", mtime_ns=NOW - 2 * YEAR), NOW) == 1 + 1 + 2


def test_size_limits_counted(tmp_path):
    db = make_db(tmp_path, [
        {"path": "/a/ok.md", "name": "ok.md"},
        {"path": "/a/tiny.md", "name": "tiny.md", "size": 100},
        {"path": "/a/huge.md", "name": "huge.md", "size": 21 * 1024 * 1024}])
    rows, st = select_candidates(db, 10, now_ns=NOW)
    assert [r["name"] for r in rows] == ["ok.md"]
    assert st["too_small"] == 1 and st["too_big"] == 1 and st["n_selected"] == 1


def test_version_dups_keep_newest(tmp_path):
    names = ["報告.docx", "報告 (1).docx", "報告_v2.docx", "報告 - コピー.docx", "報告 コピー.docx", "報告 copy.docx"]
    rows = [{"path": f"/a/{n}", "name": n, "ext": ".docx", "mtime_ns": NOW - YEAR // 2 - i * 1000}
            for i, n in enumerate(names)]
    rows.append({"path": "/b/報告 (1).docx", "name": "報告 (1).docx", "ext": ".docx", "folder": "/b"})
    db = make_db(tmp_path, rows)
    got, st = select_candidates(db, 10, now_ns=NOW)
    assert sorted(r["path"] for r in got) == ["/a/報告.docx", "/b/報告 (1).docx"]
    assert st["version_dup"] == 5


def test_folder_cap_binds_when_others_exist(tmp_path):
    many = [{"path": f"/a/f{i}.md", "name": f"f{i}.md", "folder": "/a", "mtime_ns": NOW - 1000 * i} for i in range(20)]
    other = [{"path": f"/b{j}/g.md", "name": "g.md", "folder": f"/b{j}", "root": "ダウンロード"} for j in range(20)]
    db = make_db(tmp_path, many + other)
    rows, st = select_candidates(db, 10, now_ns=NOW)
    assert len(rows) == 10
    assert sum(1 for r in rows if r["folder"] == "/a") == 2     # 10 の 2 割。ほかに十分あるので枠を守る
    assert st["folder_cap"] == 18


def test_folder_cap_fills_when_not_enough(tmp_path):
    many = [{"path": f"/a/f{i}.md", "name": f"f{i}.md", "folder": "/a"} for i in range(20)]
    db = make_db(tmp_path, many)
    rows, st = select_candidates(db, 10, now_ns=NOW)
    assert len(rows) == 10 and st["n_selected"] == 10 and st["folder_cap"] == 10


def test_review_held_unless_included(tmp_path):
    db = make_db(tmp_path, [{"path": "/a/ok.md"}, {"path": "/a/履歴書.docx", "ext": ".docx", "cls": "review"}])
    rows, st = select_candidates(db, 10, now_ns=NOW)
    assert [r["name"] for r in rows] == ["ok.md"] and st["review_held"] == 1
    rows, st = select_candidates(db, 10, now_ns=NOW, include_review=["/a/履歴書.docx"])
    assert {r["name"] for r in rows} == {"ok.md", "履歴書.docx"} and st["review_held"] == 0


def test_catalog_and_skip_classes_ignored(tmp_path):
    db = make_db(tmp_path, [{"path": "/a/ok.md"}, {"path": "/a/x.jpg", "ext": ".jpg", "cls": "catalog"}])
    rows, _ = select_candidates(db, 10, now_ns=NOW)
    assert len(rows) == 1


# ---- 抜き出し
def _build(tmp_path, home, roots=None):
    work = tmp_path / "work"
    s = Sink(work, tmp_path / "kb")
    db = work / "catalog.db"
    catalog.build_catalog(s, db, roots or [("ドキュメント", home)], skip_dir=rules.make_skip_dir([work]),
                          file_class=rules.file_class)
    return s, work, db


def _index(work):
    return [json.loads(x) for x in (work / "texts.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]


def test_run_extract_all_kinds_and_snapshot(tmp_path):
    home = tmp_path / "home"
    make_docx(home / "a.docx", ["見積の考え方", BODY], author="作者 一郎")
    make_pptx(home / "b.pptx", [["提案の骨子", BODY], ["次の一手", "小さく試す"]])
    make_xlsx(home / "c.xlsx", [["項目", "説明", "数字"]] + [[f"行{i}", "売上の見直しメモです。毎週の会議で数字を確かめる", i] for i in range(5)])
    write_text(home / "d.md", "# ふりかえり\n\n" + BODY)
    write_text(home / "e.txt", "やること\n" + BODY)
    h = make_pc_home(tmp_path / "pc")
    write_bytes(home / "p.pdf", h["good"]["pdf"].read_bytes())
    write_bytes(home / "f.txt", ("週に一度、営業の会議で数字を見直している。決め方を整える。" * 6).encode("cp932"))
    before = snapshot(home)
    s, work, db = _build(tmp_path, home)
    rows, _ = select_candidates(db, 100)
    safe_fs.OPEN_LOG.clear()
    res = run_extract(s, work, rows, workers=2)
    assert res["n_ok"] == 7 and res["skipped"] == {}
    idx = _index(work)
    assert {x["kind"] for x in idx} == {"docx", "pptx", "xlsx", "md", "txt", "pdf"}
    assert [x["tid"] for x in idx] == [f"t{i:04d}" for i in range(1, 8)]
    by = {x["path"].rsplit("\\", 1)[-1].rsplit("/", 1)[-1]: x for x in idx}
    assert by["a.docx"]["author"] == "作者 一郎"
    cp = (work / "texts" / f"{by['f.txt']['tid']}.txt").read_text(encoding="utf-8")
    assert "営業の会議" in cp
    assert snapshot(home) == before


def test_duplicates_short_unreadable(tmp_path):
    home = tmp_path / "home"
    write_text(home / "x1.md", "# 同じ\n" + BODY)
    write_text(home / "x2.md", "# 同じ\n" + BODY)
    write_text(home / "short.txt", "短い。" * 5 + " " * 300)
    write_bytes(home / "bad.docx", b"not a zip" * 100)
    s, work, db = _build(tmp_path, home)
    rows, _ = select_candidates(db, 100)
    res = run_extract(s, work, rows, workers=1)
    assert res["n_ok"] == 1
    assert res["skipped"] == {"duplicate": 1, "too_short": 1, "unreadable": 1}


def test_max_chars_head_tail(tmp_path):
    home = tmp_path / "home"
    text = "A" * 5000 + "B" * 5000 + "C" * 5000
    write_text(home / "long.md", text)
    s, work, db = _build(tmp_path, home)
    rows, _ = select_candidates(db, 10)
    res = run_extract(s, work, rows, max_chars=4000)
    out = (work / "texts" / "t0001.txt").read_text(encoding="utf-8")
    assert len(out) == 4000 and out == "A" * 3000 + "C" * 1000 and res["chars_total"] == 4000
    res = run_extract(s, work, rows, max_chars=6000)
    assert len((work / "texts" / "t0001.txt").read_text(encoding="utf-8")) == 6000


def test_timeout_counted(tmp_path, monkeypatch):
    home = tmp_path / "home"
    write_text(home / "slow.md", "# 遅い\n" + BODY)
    write_text(home / "fast.md", "# 速い\n" + BODY + "別")
    real = extract_pc.extract_text

    def fake(path, kind, max_chars):
        if "slow" in str(path):
            time.sleep(2)
        return real(path, kind, max_chars)

    monkeypatch.setattr(extract_pc, "extract_text", fake)
    s, work, db = _build(tmp_path, home)
    rows, _ = select_candidates(db, 10)
    t0 = time.time()
    res = run_extract(s, work, rows, workers=2, timeout=0.3)
    assert time.time() - t0 < 5
    assert res["skipped"] == {"timeout": 1} and res["n_ok"] == 1


def test_content_secret_not_written(tmp_path):
    home = tmp_path / "home"
    h = make_pc_home(tmp_path / "pc")
    s, work, db = _build(tmp_path, h["home"], [("ドキュメント", h["documents"])])
    rows, _ = select_candidates(db, 100)
    res = run_extract(s, work, rows, workers=2)
    assert res["skipped"].get("secret_content") == 2
    blob = "".join(p.read_text(encoding="utf-8") for p in work.rglob("*.txt"))
    assert "BEGIN RSA" not in blob and "hunter2" not in blob
