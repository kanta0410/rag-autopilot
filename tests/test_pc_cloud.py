"""クラウドだけの物は開かない・伏せる前の文を作業フォルダに置かない(設計 3.2・3.5)。親が先に書いた合格のテスト。

契約(autopilot.pc.select / autopilot.pc.extract_pc):
- select.select_candidates(db_path, limit, now_ns=None, include_review=()) -> (rows: list[dict], stats: dict)
      rows は catalog の files の行(dict)。cls が "read"(と include_review に入ったパスの "review")だけ。
      cloud_only の行は rows に入れず stats["cloud_only"] に数える。
- extract_pc.run_extract(sink, work_root, rows, max_chars=4000, workers=4, timeout=30) -> dict
      各行を safe_fs 経由で読み → content_secret なら外す → redact → 伏せた文だけを work_root/texts/<tid>.txt に書く。
      目次は work_root/texts.jsonl(1行1件: tid・path・kind・mtime_ns・size・sha256・author・chars・redactions)。
      返す: {"n_ok", "skipped": {理由: 数}, "redactions": {種類: 数}, "chars_total"}
"""
from __future__ import annotations

import json

from make_pc_home import write_text

from autopilot.pc import catalog, rules, safe_fs
from autopilot.pc.extract_pc import run_extract
from autopilot.pc.select import select_candidates
from autopilot.pc.sink import Sink

CLOUD_SIZE = 777


def _setup(tmp_path, monkeypatch):
    home = tmp_path / "pc"
    body = "週に一度、数字を見直す。小さく試してから広げる。" * 5
    write_text(home / "ふつう.md", "# ふつう\n\n" + body)
    cloud = write_text(home / "雲の上.md", "あ" * ((CLOUD_SIZE - 1) // 3) + "x" * ((CLOUD_SIZE - 1) % 3 + 1))
    assert cloud.stat().st_size == CLOUD_SIZE
    mail = "taro" + "@" + "example.com"
    write_text(home / "連絡.txt", f"連絡先は {mail} と 03-1234-5678 です。\n" + body)
    write_text(home / "鍵のメモ.txt", "-----BEGIN RSA PRIVATE KEY-----\nMIIB\n" + body)
    real = safe_fs._file_attributes
    monkeypatch.setattr(safe_fs, "_file_attributes",
                        lambda st: safe_fs.FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS if st.st_size == CLOUD_SIZE else real(st))
    work = tmp_path / "work"
    s = Sink(work, tmp_path / "kb")
    db = work / "catalog.db"
    catalog.build_catalog(s, db, [("家", home)], skip_dir=rules.make_skip_dir([work]), file_class=rules.file_class)
    return s, work, db, cloud, mail


def test_cloud_only_is_catalogued_but_never_opened(tmp_path, monkeypatch):
    s, work, db, cloud, _ = _setup(tmp_path, monkeypatch)
    rows, stats = select_candidates(db, limit=100)
    assert stats["cloud_only"] == 1
    assert str(cloud) not in {r["path"] for r in rows}
    safe_fs.OPEN_LOG.clear()
    run_extract(s, work, rows, workers=1)
    assert str(cloud) not in safe_fs.OPEN_LOG


def test_only_redacted_text_reaches_work_dir(tmp_path, monkeypatch):
    s, work, db, _, mail = _setup(tmp_path, monkeypatch)
    rows, _ = select_candidates(db, limit=100)
    res = run_extract(s, work, rows, workers=2)
    assert res["redactions"].get("メール", 0) >= 1 and res["redactions"].get("電話", 0) >= 1
    assert res["skipped"].get("secret_content", 0) == 1
    blob = ""
    for p in work.rglob("*"):
        if p.is_file() and p.suffix in (".txt", ".jsonl", ".md", ".json"):
            blob += p.read_text(encoding="utf-8", errors="ignore")
    assert mail not in blob and "03-1234-5678" not in blob
    assert "BEGIN RSA" not in blob
    index = [json.loads(x) for x in (work / "texts.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    assert len(index) == res["n_ok"] == 2
    for row in index:
        assert (work / "texts" / f"{row['tid']}.txt").exists()
