"""S1 取り込み（DESIGN 4章 S1）。モデルは使わない。資料 → ブロック・manifest.json。

出力: .autopilot/extract/<doc_id>.blocks.jsonl（1行 = 1ブロック）・.autopilot/manifest.json
止まる条件: 読めた資料 0件 / 読めない資料が 30% 超〔初期値〕。1件の失敗は記録して次へ。
"""
from __future__ import annotations

import json

from autopilot.paths import retry_io
from autopilot.stages import Ctx, StageResult
from autopilot.state import atomic_write_json, atomic_write_text
from ragkit.chunk import slug_doc_id
from ragkit.domain import load_domain
from ragkit.loader import extract_any, list_docs

MAX_UNREADABLE_RATIO = 0.30


def _domain(ctx: Ctx):
    p = ctx.paths.domain_dir / "domain.yaml"
    return load_domain(p if p.exists() else None)


def run(ctx: Ctx) -> StageResult:
    paths, cfg = ctx.paths, ctx.config
    docs_dir = paths.docs_dir(cfg)
    deny = cfg.get("safety", {}).get("deny_globs", [])
    keep, dropped = list_docs(docs_dir, deny)
    if not docs_dir.is_dir() or not keep:
        return StageResult("halt", {}, f"読む資料がありません: {docs_dir}")
    domain = _domain(ctx)

    paths.extract_dir.mkdir(parents=True, exist_ok=True)
    for old in paths.extract_dir.glob("*.blocks.jsonl"):
        retry_io(old.unlink)

    docs, unreadable, taken = [], [], set()
    for p in keep:
        rel = p.relative_to(docs_dir).as_posix()
        try:
            doc = extract_any(p, domain, root=docs_dir)
        except Exception as e:  # noqa: BLE001  1件の失敗は記録して次へ
            unreadable.append({"file": rel, "reason": str(e) if e.__class__.__name__ == "UnreadableDoc"
                               else f"{type(e).__name__}: {e}"})
            ctx.log(f"× 読めない: {rel}")
            continue
        doc_id = slug_doc_id(doc.file_name, taken)
        lines = [json.dumps({"kind": b.kind, "text": b.text, "page": b.page, "level": b.level, "number": b.number},
                            ensure_ascii=False) for b in doc.blocks]
        atomic_write_text(paths.extract_dir / f"{doc_id}.blocks.jsonl", "\n".join(lines) + "\n")
        warnings = []
        if not any(b.kind == "heading" for b in doc.blocks):
            warnings.append("見出しが見つかりません")
        docs.append({"doc_id": doc_id, "file": rel, "title": doc.title, "sha256": doc.sha256, "pages": doc.n_pages,
                     "chars": sum(len(b.text) for b in doc.blocks), "blocks": len(doc.blocks),
                     "kind": p.suffix.lower().lstrip("."), "warnings": warnings})

    manifest = {"docs": docs, "unreadable": unreadable, "excluded": [p.relative_to(docs_dir).as_posix() for p in dropped]}
    atomic_write_json(paths.manifest_file, manifest)
    if not docs:
        return StageResult("halt", {"manifest": str(paths.manifest_file)}, "読めた資料が 0 件です")
    ratio = len(unreadable) / (len(docs) + len(unreadable))
    if ratio > MAX_UNREADABLE_RATIO:
        return StageResult("halt", {"manifest": str(paths.manifest_file)},
                           f"読めない資料が {ratio:.0%}（{len(unreadable)} 件）あります。manifest.json を見てください")
    return StageResult("done", {"manifest": str(paths.manifest_file), "docs": len(docs)},
                       f"S1 OK（資料 {len(docs)} 件・読めない {len(unreadable)} 件・外した {len(dropped)} 件）")
