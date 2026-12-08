"""除外・許可・範囲の決まり(設計 3.3・3.4)。作りものの家だけを歩く。"""
from __future__ import annotations

from pathlib import Path

import pytest

from make_pc_home import make_pc_home
from pc_ast_rules import check_pc_package

from autopilot.pc import safe_fs
from autopilot.pc.known_folders import ScopeEntry, dedupe_roots, default_scope, refuse_reason
from autopilot.pc.rules import READ_EXTS, dir_excluded, file_class, make_skip_dir


@pytest.fixture()
def home(tmp_path):
    return make_pc_home(tmp_path)


def _excluded(p: Path, r: dict) -> bool:
    home = r["home"]
    if file_class(p.name)[0] in ("exclude", "skip"):
        return True
    for parent in p.parents:
        if parent == r["base"]:
            break
        if dir_excluded(parent.name):
            return True
        if parent == home.parent and refuse_reason(p, home):   # ほかの利用者・Public
            return True
    return refuse_reason(p, home) is not None


def test_read_exts():
    assert READ_EXTS == {".txt", ".md", ".docx", ".pdf", ".pptx", ".xlsx"}


def test_secrets_all_excluded(home):
    for k, p in home["secret"].items():
        assert _excluded(Path(p), home), k


def test_classes(home):
    for k, p in home["review"].items():
        assert file_class(Path(p).name)[0] == "review", k
    for k, p in home["good"].items():
        want = "review" if "見積" in Path(p).name else "read"   # 設計 3.4: 見積は要確認の束
        assert file_class(Path(p).name)[0] == want, k
    for k, p in home["legacy"].items():
        assert file_class(Path(p).name) == ("catalog", None), k
    assert file_class("~$見積.docx") == ("skip", "lock")
    assert file_class("作業中.tmp") == ("skip", "tmp")
    assert file_class("Thumbs.db") == ("skip", "system")
    assert file_class("a.LNK") == ("skip", "system")


def test_exclude_priority_and_globs():
    assert file_class(".env") == ("exclude", "鍵")
    assert file_class(".env.local") == ("exclude", "鍵")
    assert file_class("id_rsa") == ("exclude", "鍵")
    assert file_class("My_Token.txt") == ("exclude", "鍵")
    assert file_class("PASSWORD一覧.xlsx") == ("exclude", "パスワード管理")
    assert file_class("recovery-code-x.txt")[0] == "exclude"
    assert file_class("a.pst") == ("exclude", "メール")
    assert file_class("履歴書_token.docx")[0] == "exclude"
    assert file_class("履歴書.png") == ("catalog", None)   # review は読む拡張子だけ
    assert file_class("契約書.md") == ("review", "契約書")


@pytest.mark.parametrize("name,kind", [
    (".ssh", "鍵"), (".SSH", "鍵"), ("01-private", "鍵"), ("KeePass2", "パスワード管理"),
    ("User Data", "ブラウザ"), ("Outlook ファイル", "メール"), ("AppData", "システム"),
    ("Program Files (x86)", "システム"), (".git", "システム"), ("共有ドライブ", "共有"),
    ("Shared drives", "共有"), (".shortcut-targets-by-id", "共有"), ("OneDrive - Example", "共有"),
])
def test_dir_excluded(name, kind):
    assert dir_excluded(name) == kind


def test_dir_not_excluded():
    for n in ("Documents", "OneDrive", "マイドライブ", "仕事 資料", "Public"):
        assert dir_excluded(n) is None, n


def test_make_skip_dir_extra(tmp_path):
    kb, work = tmp_path / "kb", tmp_path / "work"
    s = make_skip_dir([kb, work])
    assert s(kb) and s(kb / "sub") and s(work / "a" / "b")
    assert not s(tmp_path / "kb2") and not s(tmp_path / "docs")
    assert s(tmp_path / ".ssh")


def test_walk_skips_excluded(home):
    safe_fs.OPEN_LOG.clear()
    files = [f.path for f in safe_fs.walk(home["home"], skip_dir=make_skip_dir())]
    assert files
    bad = (".ssh", "AppData", "User Data", "Outlook ファイル", ".git", ".aws")
    for p in files:
        assert not any(part in bad for part in p.relative_to(home["home"]).parts), p
    assert safe_fs.OPEN_LOG == []


def test_refuse_reason(home, tmp_path):
    h = home["home"]
    assert refuse_reason(h.parent / "otheruser", h)
    assert refuse_reason(h.parent / "Public", h)
    assert refuse_reason(h.parent / "Public" / "Documents", h)
    assert refuse_reason(Path(h.anchor), h)
    bs = chr(92)
    assert refuse_reason(Path(bs * 2 + "server" + bs + "share"), h)
    assert refuse_reason(bs * 2 + "server" + bs + "share", h)
    assert refuse_reason(h / "Documents", h) is None
    assert refuse_reason(h, h) is None


def test_default_scope(home):
    h = home["home"]
    biz = h / "OneDrive - Example"
    known = {"Documents": home["documents"], "Desktop": home["desktop"], "Downloads": home["downloads"]}
    env = {"OneDriveConsumer": str(home["onedrive"]), "OneDriveCommercial": str(biz)}
    sc = default_scope(known, env, [home["gdrive"]])
    by = {e.label: e for e in sc}
    assert len(sc) == 6
    assert all(isinstance(e, ScopeEntry) for e in sc)
    assert by["OneDrive(会社・学校)"].default_on is False
    assert all(e.default_on for e in sc if e.label != "OneDrive(会社・学校)")
    assert by["OneDrive(個人)"].path == home["onedrive"]


def test_default_scope_missing_dropped(home):
    sc = default_scope({"Documents": home["documents"], "Desktop": home["base"] / "nope"}, {}, [])
    assert [e.label for e in sc] == ["ドキュメント"]


def test_default_scope_documents_inside_onedrive(home):
    od = home["onedrive"]
    docs = od / "Documents"
    docs.mkdir()
    sc = default_scope({"Documents": docs}, {"OneDriveConsumer": str(od)}, [])
    assert [e.path for e in sc] == [od]


def test_dedupe_roots(tmp_path):
    a, b = tmp_path / "a", tmp_path / "a" / "b"
    c = tmp_path / "ab"
    assert dedupe_roots([b, a, c, a]) == [a, c]


def test_ast_clean():
    assert check_pc_package() == []
