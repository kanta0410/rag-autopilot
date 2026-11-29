"""構造チャンク: 見出しで分け・表は切らず・長い節だけ段落で分け・メタデータを付ける。

ルール（CLAUDE.md の「この構成を守る」の中身）:
  1. 見出し（章・節）ごとに1チャンクが基本。
  2. 表は途中で切らない（表1つが上限を超えても1チャンク）。
  3. max_chunk_chars（既定 800 字）を超える節だけ、段落の境目で分ける。前の塊の最後の1文を重ねる。
  4. メタデータ: 文書名・文書番号・ページ範囲・章>節の道すじ・文書の種類・コード（正規表現）。
  5. 検索用の文字列 search_text には、道すじを頭に付ける（検索で見出しも効くように）。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .domain import Domain
from .chunk_policy import (effective, group_by_page, hard_cut, load_policy, qa_groups,
                           row_parts)
from .extract import Block, ExtractedDoc

OVERLAP_PREFIX = "（前の続き）"


@dataclass
class Chunk:
    chunk_id: str = ""
    doc_id: str = ""
    doc_name: str = ""
    file_name: str = ""
    doc_no: str | None = None
    rev: str | None = None
    page_start: int = 0
    page_end: int = 0
    chapter: str | None = None
    heading_no: str | None = None
    heading: str = ""
    section_path: str = ""
    doc_type: str = ""
    priority: int | None = None
    primary_code: str | None = None
    codes: list = field(default_factory=list)   # [{"code","kind"}]
    has_table: bool = False
    part: str | None = None
    body: str = ""
    search_text: str = ""


def slug_doc_id(file_name: str, taken: set) -> str:
    base = re.sub(r"[^0-9A-Za-z]+", "-", file_name.rsplit(".", 1)[0]).strip("-").lower()[:16] or "doc"
    cand, n = base, 2
    while cand in taken:
        cand, n = f"{base}{n}", n + 1
    taken.add(cand)
    return cand


def explode_long_paras(blocks: list, max_chars: int) -> list:
    """段落の区切りが取れず1つの段落が上限を超えたときの保険: 文の境目で上限以下の段落に分ける（表は触らない）。"""
    out = []
    for b in blocks:
        if b.kind != "para" or len(b.text) <= max_chars:
            out.append(b)
            continue
        cur = ""
        for s in [x for x in re.split(r"(?<=[。.!?！？])\s*", b.text) if x]:
            if cur and len(cur) + len(s) > max_chars:
                out.append(Block("para", cur, b.page))
                cur = ""
            cur += s
        if cur:
            out.append(Block("para", cur, b.page))
    return out


def split_blocks(blocks: list, max_chars: int, overlap: int = 1, hard: bool = False) -> list:
    """blocks を max_chars 以下の塊に。表は切らない。段落の境目で分け、前の塊の最後の overlap 文を重ねる。
    hard=True（fixed 用）は、1文が上限を超えるときも上限ちょうどで切る。"""
    blocks = explode_long_paras(blocks, max_chars)
    if hard:
        blocks = hard_cut(blocks, max_chars)
    if sum(len(b.text) for b in blocks) <= max_chars:
        return [blocks]
    parts, cur, size = [], [], 0
    for b in blocks:
        if cur and size + len(b.text) > max_chars:
            parts.append(cur)
            last = next((x for x in reversed(cur) if x.kind == "para" and not x.text.startswith(OVERLAP_PREFIX)), None)
            cur, size = [], 0
            if last and overlap > 0:
                sents = [s for s in re.split(r"(?<=[。.!?！？])\s*", last.text) if s]
                if sents:
                    ov = Block("para", OVERLAP_PREFIX + "".join(sents[-overlap:]), last.page)
                    cur, size = [ov], len(ov.text)
        cur.append(b)
        size += len(b.text)
    if cur:
        parts.append(cur)
    return parts


def _section_parts(blocks: list, eff: dict) -> list:
    """節の中身を、方針の単位に従って塊（ブロックの列）に分ける。"""
    mc, ov, unit = eff["max_chars"], eff["overlap_sentences"], eff["unit"]
    if unit == "table_row" or eff["table"] == "row_with_header":
        parts, run = [], []

        def flush():
            if run:
                parts.extend(split_blocks(list(run), mc, ov))
                run.clear()
        for b in blocks:
            if b.kind == "table":
                flush()
                parts.extend(row_parts(b, True))
            else:
                run.append(b)
        flush()
        return parts or [blocks]
    if unit == "qa_pair":
        groups = qa_groups(blocks)
        if groups is not None:
            return groups   # 問いと答えの組は切らない
    if unit == "page":
        return [p for g in group_by_page(blocks) for p in split_blocks(g, mc, ov)]
    return split_blocks(blocks, mc, ov, hard=(unit == "fixed"))


def build_chunks(doc: ExtractedDoc, domain: Domain, doc_id: str, doc_no=None, rev=None) -> list:
    """方針（RAGKIT_CHUNKING か domain/chunking.yaml。無ければ rag-kit の既定）に従って切る。"""
    return build_chunks_with_policy(doc, domain, doc_id, doc_no, rev, load_policy())


def _sections(doc: ExtractedDoc, domain: Domain, policy: dict) -> list:
    sections = []
    chapter = None
    cur = None
    sticky_ctx = []
    sticky = None   #直近の見出しにあった「名前だけ出る種類」のコード（速報番号など）。後続の節も同じ速報の本文
    for b in doc.blocks:
        if b.kind == "heading":
            new_chapter = (f"{b.number}. {b.text}" if b.number else b.text) if b.level <= 1 else chapter
            dt, _ = domain.classify(doc.file_name, f"{new_chapter or ''} {b.text}")
            kinds = effective(policy, dt, domain)["sticky_code_kinds"]
            hc = [c for c, k in domain.extract_codes(b.text) if k in kinds]
            if hc:
                sticky = hc[0]
                sticky_ctx = [b.text]
            elif sticky_ctx and cur is not None and not cur["blocks"] and cur["sticky"] == sticky:
                sticky_ctx.append(b.text)   # 速報番号だけの見出しに続く題名の見出し
            chapter = new_chapter
            cur = {"chapter": chapter, "no": b.number, "heading": b.text, "level": b.level, "blocks": [], "sticky": sticky,
                   "ctx": " ".join(sticky_ctx) if sticky else None}
            sections.append(cur)
            continue
        if cur is None:   # 見出しの前の文章（表紙など）
            cur = {"chapter": None, "no": None, "heading": doc.title, "level": 0, "blocks": [], "sticky": None}
            sections.append(cur)
        cur["blocks"].append(b)
    return sections


def _flat_sections(doc: ExtractedDoc, unit: str) -> list:
    """fixed・page: 見出しを無視して本文を通しで切る。見出しと表も本文として入れる（字を落とさない）。"""
    flat = [Block("para", (f"{b.number} {b.text}" if b.number else b.text), b.page) if b.kind == "heading" else b
            for b in doc.blocks]
    base = {"chapter": None, "no": None, "level": 0, "sticky": None, "flat": True}
    if unit == "fixed":
        return [dict(base, heading=doc.title, blocks=flat)]
    out, pg = [], None
    for b in flat:
        if not out or b.page != pg:
            out.append(dict(base, heading=f"p.{b.page}", blocks=[], path=f"{doc.title} > p.{b.page}"))
            pg = b.page
        out[-1]["blocks"].append(b)
    return out


def build_chunks_with_policy(doc: ExtractedDoc, domain: Domain, doc_id: str, doc_no, rev, policy: dict) -> list:
    doc_eff = effective(policy, domain.classify(doc.file_name, "")[0], domain)
    if doc_eff["unit"] in ("fixed", "page"):
        sections = _flat_sections(doc, doc_eff["unit"])
    else:
        sections = _sections(doc, domain, policy)

    title_no = f"{doc.title}（{doc_no} {rev}）" if doc_no and rev else (f"{doc.title}（{doc_no}）" if doc_no else doc.title)
    kept = []
    for sec in sections:
        if not sec["blocks"]:
            continue
        if not sec.get("flat") and sec["level"] <= 1 and sec["heading"] == doc.title and sum(len(b.text) for b in sec["blocks"]) < 60:
            continue   # 表紙（題名と文書番号だけ）。文書番号は documents 表に入る
        sec["dt"], sec["pr"] = domain.classify(doc.file_name, f"{sec['chapter'] or ''} {sec['heading']}")
        sec["eff"] = doc_eff if sec.get("flat") else effective(policy, sec["dt"], domain)
        small = sec["eff"]["merge_short_below"]
        if (kept and small and sec["eff"]["unit"] == "heading" and sum(len(b.text) for b in sec["blocks"]) < small
                and kept[-1]["eff"]["unit"] == "heading"):
            # 短い節は前の節に足す。見出しの字も本文に残す
            head = f"{sec['no']} {sec['heading']}" if sec["no"] else sec["heading"]
            kept[-1]["blocks"] = kept[-1]["blocks"] + [Block("para", head, sec["blocks"][0].page)] + sec["blocks"]
            continue
        kept.append(sec)

    out = []
    for sec in kept:
        dt, pr, eff = sec["dt"], sec["pr"], sec["eff"]
        if sec.get("path"):
            path = sec["path"]
        elif sec["level"] >= 2 and sec["chapter"]:
            path = f"{doc.title} > {sec['chapter']} > {(sec['no'] + ' ') if sec['no'] else ''}{sec['heading']}"
        elif sec["level"] >= 1 or sec["chapter"]:
            path = f"{doc.title} > {sec['chapter'] or sec['heading']}"
        else:
            path = doc.title
        ctx = sec.get("ctx")
        if ctx and ctx not in path and sec["heading"] not in ctx:
            # 速報の「1. 対象」「3. 必須対応」などは、速報番号と題名を道すじに足す（検索で速報の話だと分かるように）
            path = f"{doc.title} > {ctx} > {(sec['no'] + ' ') if sec['no'] else ''}{sec['heading']}"
        parts = _section_parts(sec["blocks"], eff)
        for i, part in enumerate(parts):
            body = "\n".join(b.text for b in part)
            pages = [b.page for b in part]
            header = f"[{title_no} / {dt}] {path}"
            codes = domain.extract_codes(header + "\n" + body)
            if doc_no and doc_no not in {c for c, _ in codes}:
                codes.append((doc_no, "doc"))
            head_codes = [c for c, _ in domain.extract_codes(sec["heading"])]
            search_head = header if eff["path_prefix"] else sec["heading"]
            out.append(Chunk(
                doc_id=doc_id, doc_name=doc.title, file_name=doc.file_name, doc_no=doc_no, rev=rev,
                page_start=min(pages), page_end=max(pages), chapter=sec["chapter"], heading_no=sec["no"],
                heading=sec["heading"], section_path=path, doc_type=dt, priority=pr,
                primary_code=sec.get("sticky") or (head_codes[0] if head_codes else None),
                codes=[{"code": c, "kind": k} for c, k in codes],
                has_table=any(b.kind == "table" for b in part),
                part=f"{i + 1}/{len(parts)}" if len(parts) > 1 else None,
                body=body, search_text=search_head + "\n" + body))
    for i, c in enumerate(out):
        c.chunk_id = f"{doc_id}-p{c.page_start}-{i:03d}"
    return out


def parse_doc_no(domain: Domain, first_page_text: str):
    if not domain._doc_no:
        return None, None
    m = domain._doc_no.search(first_page_text or "")
    if not m:
        return None, None
    g = m.groups()
    return (g[0] if g else m.group(0)), (g[1] if len(g) > 1 else None)
