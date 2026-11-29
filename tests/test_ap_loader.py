"""T04: 資料の読み込み（PDF・Markdown・テキスト・秘密の除外）。架空の資料（ひまわりポンプ HP-200）だけを使う。"""
import builtins
import hashlib
import json
from pathlib import Path

import pytest

from autopilot.config import build_config
from autopilot.extract_stage import run as run_s1
from autopilot.paths import Paths
from autopilot.stages import Ctx
from autopilot.state import State
from ragkit.chunk import build_chunks
from ragkit.extract_text import PAGE_CHARS, extract_text_file
from ragkit.loader import DEFAULT_DENY_GLOBS, extract_any, list_docs
from ragkit.store import connect, ingest

SENT = "ポンプの吸込口は水面より下に置く。"
MD = "# 設置\n\n## 1. 場所\n\n" + SENT + "\n\n| 部品 | 数 |\n|---|---|\n| ねじ | 4 |\n\n## 2. 配線\n\n端子は L1 と T1。\n"
EXAMPLE = Path(__file__).resolve().parents[1] / "domain" / "example.yaml"


def write(path: Path, text: str, newline: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.replace("\n", newline).encode("utf-8"))


def blocks_of(doc):
    return [(b.kind, b.text, b.page, b.level, b.number) for b in doc.blocks]


def make_ctx(tmp_path, docs_dir):
    paths = Paths(tmp_path / "repo")
    paths.ensure()
    return Ctx(build_config({"docs_dir": str(docs_dir)}), paths, State(paths.state_file), log=lambda s: None), paths


def test_crlf_and_lf_give_identical_blocks_and_pages(tmp_path, domain):
    long_md = MD + "\n".join(f"段落{i} " + "あ" * 400 + "\n" for i in range(20))
    a, b, c_ = tmp_path / "a.md", tmp_path / "b.md", tmp_path / "c.md"
    write(a, long_md, "\n")
    write(b, long_md, "\r\n")
    write(c_, long_md, "\r")   # 旧い Mac 形式（CR のみ）
    da, db_ = extract_any(a, domain), extract_any(b, domain)
    assert blocks_of(da) == blocks_of(db_) == blocks_of(extract_any(c_, domain))
    assert da.n_pages == db_.n_pages and da.n_pages > 1
    assert da.sha256 != db_.sha256   # manifest の sha256 は元のバイトのまま
    ca, cb = build_chunks(da, domain, "x"), build_chunks(db_, domain, "x")
    key = lambda cs: [(c.body, c.page_start, c.page_end, c.chunk_id) for c in cs]  # noqa: E731
    assert key(ca) == key(cb)
    # 写し（quote）の照合も同じ結果
    assert [SENT in c.body for c in ca] == [SENT in c.body for c in cb] and any(SENT in c.body for c in ca)


def test_utf8_bom_is_stripped(tmp_path, domain):
    p = tmp_path / "bom.md"
    p.write_bytes(b"\xef\xbb\xbf" + "# 題名\n\n本文です。\n".encode("utf-8"))
    d = extract_any(p, domain)
    assert d.blocks[0].kind == "heading" and d.blocks[0].text == "題名"
    assert "﻿" not in "".join(b.text for b in d.blocks) and d.title == "題名"


def test_markdown_headings_tables_codeblocks_to_blocks(tmp_path, domain):
    p = tmp_path / "m.md"
    write(p, "# 大見出し\n\n## 1.2 小見出し\n\n本文1\n本文2\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n"
             "```\nline1\n\n# not heading\n```\n\n終わり\n", "\n")
    bl = extract_any(p, domain).blocks
    assert (bl[0].kind, bl[0].level, bl[0].text) == ("heading", 1, "大見出し")
    assert (bl[1].kind, bl[1].level, bl[1].number, bl[1].text) == ("heading", 2, "1.2", "小見出し")
    assert bl[2].kind == "para" and bl[2].text == "本文1\n本文2"
    tables = [b for b in bl if b.kind == "table"]
    assert len(tables) == 1 and tables[0].text == "| a | b |\n|---|---|\n| 1 | 2 |"
    code = [b for b in bl if "line1" in b.text]
    assert len(code) == 1 and "# not heading" in code[0].text and code[0].kind == "para"
    assert sum(b.kind == "heading" for b in bl) == 2


def test_text_paragraphs_and_numbered_headings(tmp_path, domain):
    p = tmp_path / "t.txt"
    write(p, "点検メモ\n\n1. 日常点検\n\n毎日見る。\n続きの行。\n\n第2章 月次\n\n1.1 フィルタ\n\n洗う。\n", "\n")
    bl = extract_any(p, domain).blocks
    assert bl[0].kind == "para" and bl[0].text == "点検メモ"   # 番号なしの題は段落（見出しにしない）
    assert (bl[1].kind, bl[1].number, bl[1].level, bl[1].text) == ("heading", "1", 1, "日常点検")
    assert any(b.kind == "para" and b.text == "毎日見る。\n続きの行。" for b in bl)
    assert any(b.kind == "heading" and b.text.startswith("第2章") for b in bl)
    sub = next(b for b in bl if b.number == "1.1")
    assert sub.level == 2 and sub.text == "フィルタ"


def test_pseudo_pages_every_3000_chars(tmp_path):
    p = tmp_path / "long.txt"
    write(p, "\n\n".join("あ" * 999 for _ in range(10)), "\n")   # 各ブロックは 999字 + 改行 1 = 1000
    d = extract_text_file(p)
    assert PAGE_CHARS == 3000
    assert [b.page for b in d.blocks] == [1, 1, 1, 2, 2, 2, 3, 3, 3, 4]
    assert d.n_pages == 4
    assert extract_text_file(p, page_chars=1000).n_pages == 10


def test_secret_like_files_are_never_opened(tmp_path, monkeypatch, domain):
    root = tmp_path / "docs"
    write(root / "ok.md", "# 正常\n\n本文。\n", "\n")
    for s in [".env", "a.pem", "id_ed25519", ".secrets/x.txt"]:
        write(root / s, "SECRET=1\n", "\n")
    opened = []
    real_open, real_rb, real_rt = builtins.open, Path.read_bytes, Path.read_text

    def spy_open(f, *a, **k):
        opened.append(str(f))
        return real_open(f, *a, **k)

    def spy_rb(self, *a, **k):
        opened.append(str(self))
        return real_rb(self, *a, **k)

    def spy_rt(self, *a, **k):
        opened.append(str(self))
        return real_rt(self, *a, **k)
    monkeypatch.setattr(builtins, "open", spy_open)
    monkeypatch.setattr(Path, "read_bytes", spy_rb)
    monkeypatch.setattr(Path, "read_text", spy_rt)
    keep, dropped = list_docs(root, DEFAULT_DENY_GLOBS)
    res = ingest(str(root), domain, str(tmp_path / "x.db"))
    monkeypatch.undo()
    assert [p.name for p in keep] == ["ok.md"]
    assert len(dropped) == 4 and len(res["excluded"]) == 4
    bad = [o for o in opened if any(s in o.replace("\\", "/") for s in ("/.env", "a.pem", "id_ed25519", ".secrets"))]
    assert bad == []
    assert any("ok.md" in o for o in opened)   # 見張りが効いている


def test_only_docs_dir_is_read(tmp_path, domain):
    outside = tmp_path / "outside"
    write(outside / "other.md", "# 外\n\n外の本文。\n", "\n")
    root = tmp_path / "docs"
    write(root / "ok.md", "# 中\n\n[外へのリンク](../outside/other.md) と [絶対](" + (outside / "other.md").as_posix() + ")\n", "\n")
    keep, _ = list_docs(root)
    assert [p.name for p in keep] == ["ok.md"]
    link = root / "link.md"
    try:
        link.symlink_to(outside / "other.md")
    except (OSError, NotImplementedError):
        link = None   # 記号リンクを作れない環境（Windows の一般権限）。リンクの部分だけ飛ばす
    keep, _ = list_docs(root)
    assert [p.name for p in keep] == ["ok.md"]
    ingest(str(root), domain, str(tmp_path / "x.db"))
    db = connect(str(tmp_path / "x.db"))
    try:
        assert "外の本文" not in " ".join(r["body"] for r in db.execute("SELECT body FROM chunks"))
    finally:
        db.close()


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    pytest.importorskip("reportlab")
    from make_sample_corpus import make_corpus
    d = tmp_path_factory.mktemp("corpus") / "docs"
    make_corpus(d)
    return d


def copy_corpus(src: Path, dst: Path) -> Path:
    dst.mkdir(parents=True, exist_ok=True)
    for p in src.iterdir():
        (dst / p.name).write_bytes(p.read_bytes())
    return dst


def test_scanned_pdf_is_reported_not_crashing(corpus, tmp_path, domain):
    from reportlab.pdfgen import canvas
    root = copy_corpus(corpus, tmp_path / "docs")
    c = canvas.Canvas(str(root / "scan.pdf"))
    c.rect(50, 50, 100, 100)   # 文字なし（スキャン PDF の代わり）
    c.save()
    res = ingest(str(root), domain, str(tmp_path / "x.db"))
    assert [s["file"] for s in res["skipped"]] == ["scan.pdf"] and "スキャン" in res["skipped"][0]["reason"]
    assert res["documents"] == 6
    # S1 でも一覧に出て、ほかは進む（1/7 = 14% < 30%）
    ctx, paths = make_ctx(tmp_path, root)
    r = run_s1(ctx)
    assert r.status == "done"
    man = json.loads(paths.manifest_file.read_text(encoding="utf-8"))
    assert [u["file"] for u in man["unreadable"]] == ["scan.pdf"] and len(man["docs"]) == 6


def test_ingest_mixed_corpus_counts(corpus, tmp_path, domain):
    out = str(tmp_path / "rag.db")
    res = ingest(str(corpus), domain, out)
    assert res["documents"] == 6 and res["skipped"] == [] and res["excluded"] == []
    assert len(res["corpus_sha256"]) == 64
    assert res["corpus_sha256"] == ingest(str(corpus), domain, str(tmp_path / "again.db"))["corpus_sha256"]
    db = connect(out)
    try:
        docs = db.execute("SELECT doc_id, pages, sha256 FROM documents").fetchall()
        assert len(docs) == 6 and all(d["sha256"] and d["pages"] >= 1 for d in docs)
        for d in docs:
            covered = set()
            for r in db.execute("SELECT page_start, page_end FROM chunks WHERE doc_id=?", (d["doc_id"],)):
                covered.update(range(r[0], r[1] + 1))
            assert set(range(1, d["pages"] + 1)) <= covered, d["doc_id"]   # 全ページ（疑似ページ）にチャンクがある
    finally:
        db.close()


def test_pdf_dir_alias_still_works(sample_pdf_dir, tmp_path, domain):
    from ragkit.cli import main
    base = ["--domain", str(EXAMPLE)]
    assert main(["--db", str(tmp_path / "a.db")] + base + ["ingest", "--pdf-dir", str(sample_pdf_dir),
                 "--chunks-out", str(tmp_path / "c1.jsonl")]) == 0
    assert main(["--db", str(tmp_path / "b.db")] + base + ["ingest", "--docs-dir", str(sample_pdf_dir),
                 "--chunks-out", str(tmp_path / "c2.jsonl")]) == 0
    assert (tmp_path / "c1.jsonl").read_bytes() == (tmp_path / "c2.jsonl").read_bytes()
    assert ingest(str(sample_pdf_dir), domain, str(tmp_path / "c.db"))["documents"] == 2


def test_extract_stage_writes_blocks_and_manifest(corpus, tmp_path):
    root = copy_corpus(corpus, tmp_path / "docs")
    (root / ".env").write_text("X=1", encoding="utf-8")
    ctx, paths = make_ctx(tmp_path, root)
    res = run_s1(ctx)
    assert res.status == "done"
    man = json.loads(paths.manifest_file.read_text(encoding="utf-8"))
    assert len(man["docs"]) == 6 and man["excluded"] == [".env"]
    for d in man["docs"]:
        assert len(d["sha256"]) == 64 and d["pages"] >= 1 and "warnings" in d and d["chars"] > 0
        lines = (paths.extract_dir / f"{d['doc_id']}.blocks.jsonl").read_text(encoding="utf-8").splitlines()
        assert len(lines) == d["blocks"] and json.loads(lines[0])["kind"] in ("heading", "para", "table")
    md = next(d for d in man["docs"] if d["file"] == "04_setup.md")
    assert md["sha256"] == hashlib.sha256((root / "04_setup.md").read_bytes()).hexdigest()
    # 資料が 0 件なら止まる
    empty = tmp_path / "empty"
    empty.mkdir()
    ctx0, _ = make_ctx(tmp_path / "r2", empty)
    assert run_s1(ctx0).status == "halt"
