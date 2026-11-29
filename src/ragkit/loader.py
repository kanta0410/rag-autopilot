"""資料の読み込み口。PDF・Markdown・テキストを同じ ExtractedDoc にそろえる。

- 秘密らしい名前のファイルは、名前だけで外す（中身は開かない・数えない）。
- 読むのは docs_dir の中だけ。外を指す記号リンク（シンボリックリンク）は追わない。
"""
from __future__ import annotations

import fnmatch
from pathlib import Path, PurePosixPath

from .extract import ExtractedDoc, extract_pdf
from .extract_text import extract_text_file
from .safe_text import iter_files, within_root

DOC_EXTS = (".pdf", ".md", ".markdown", ".txt")
DEFAULT_DENY_GLOBS = [".env", ".env.*", "*.pem", "*.key", "id_*", ".secrets/**", "01-private/**",
                      "*credentials*.json", ".ssh/**"]


class UnreadableDoc(Exception):
    """読めない資料（スキャン PDF で文字が無い・壊れている・空）。"""


def is_denied(rel_path: str, deny_globs) -> bool:
    rel = PurePosixPath(str(rel_path).replace("\\", "/"))
    parts = [x.lower() for x in rel.parts]
    full = rel.as_posix().lower()
    for g in deny_globs:
        g = g.replace("\\", "/").lower()
        if g.endswith("/**"):
            if g[:-3] in parts[:-1] or fnmatch.fnmatch(full, g[:-3] + "/*"):
                return True
        elif fnmatch.fnmatch(parts[-1], g) or fnmatch.fnmatch(full, g):
            return True
    return False


def list_docs(docs_dir, deny_globs=None) -> tuple[list[Path], list[Path]]:
    """(読むもの, 外したもの)。名前だけで決める。ファイルは開かない。"""
    deny = DEFAULT_DENY_GLOBS if deny_globs is None else list(deny_globs)
    root = Path(docs_dir)
    keep: list[Path] = []
    drop: list[Path] = []
    if not root.is_dir():
        return keep, drop
    real_root = root.resolve()
    # 記号リンクのディレクトリには降りない。ファイルのリンクは、解決先が root の中のときだけ読む。
    for p in sorted(iter_files(root), key=lambda x: x.as_posix()):
        try:
            rel = p.relative_to(root).as_posix()
            is_file = p.is_file()
        except (OSError, ValueError):
            continue
        if not is_file:
            continue
        if is_denied(rel, deny):
            drop.append(p)
            continue
        if not within_root(real_root, p):
            drop.append(p)
            continue
        if p.suffix.lower() in DOC_EXTS:
            keep.append(p)
    return keep, drop


def extract_any(path, domain, root=None) -> ExtractedDoc:
    """拡張子で読み分ける。文字が取れなければ UnreadableDoc。

    root を渡したときは、解決した実体がその中にあるときだけ開く（記号リンクの付け替え対策）。
    """
    path = Path(path)
    if root is not None and not within_root(root, path):
        raise UnreadableDoc("資料フォルダの外は読みません")
    ext = path.suffix.lower()
    if ext == ".pdf":
        doc = extract_pdf(path, header_margin=domain.header_margin, body_ratio=domain.body_font_ratio)
        if sum(len(b.text) for b in doc.blocks) == 0:
            raise UnreadableDoc("文字が取れません（スキャン PDF の可能性。非対応）")
    elif ext in (".md", ".markdown", ".txt"):
        doc = extract_text_file(path)
        if sum(len(b.text) for b in doc.blocks) == 0:
            raise UnreadableDoc("中身が空です")
    else:
        raise UnreadableDoc(f"非対応の形式です: {ext}")
    return doc
