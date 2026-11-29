"""S2 解析（DESIGN 4章 S2・AGENTS_PLAN R1〜R4）。資料を複数の役で解析し、corpus_profile.json と domain/domain.yaml を作る。

流れ: コードで数える → 文書プロファイラ（文書ごと・並列・再開できる）→ 関係と矛盾さがし → 統合役 →
      コードの検査（落ちた項目は 1回だけ統合役に直させ、残りは外す）→ 論破役（「外す」だけ自動で反映）→ 保存。
統合役が 2回失敗したら、最小の設定（コードなし・種類 1つ）で進み、domain_fallback=true を残す。
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from autopilot import corpus_stats as cs
from autopilot import domain_draft as dd
from autopilot.llm_pool import extract_json
from autopilot.stages import Ctx, StageResult
from autopilot.state import atomic_write_json, read_json
from ragkit.safe_text import fence

PROMPT_DIR = Path(__file__).resolve().parent / "prompts"
LONG_DOC_CHARS = 60000       # これを超える文書は節の抜き取りを変えて追加で読む（最大 3回）
MAX_PROFILE_READS = 3
MAX_RELATION_PAIRS = 30
CRITIC_EXCERPTS = 10


def load_prompt(name: str) -> str:
    return (PROMPT_DIR / f"{name}.md").read_text(encoding="utf-8")


def _dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False)


# ---------------------------------------------------------------- R1 文書プロファイラ
def _merge_profiles(profiles: list[dict]) -> dict:
    base = dict(profiles[0])
    for p in profiles[1:]:
        for k in ("code_candidates", "alias_candidates", "references", "exceptions", "question_angles"):
            have = {_dumps(x) for x in base.get(k) or []}
            base[k] = list(base.get(k) or []) + [x for x in p.get(k) or [] if _dumps(x) not in have]
    return base


def _read_count(chars: int) -> int:
    return min(MAX_PROFILE_READS, 1 + max(0, (chars - 1) // LONG_DOC_CHARS))


def profile_docs(ctx: Ctx, docs: list[dict], seed: int) -> tuple[dict[str, dict], list[str]]:
    """文書ごとにプロファイルを作る。できているものは呼ばない（再開）。返す: (プロファイル, 失敗した doc_id)。"""
    paths = ctx.paths
    paths.profiles_dir.mkdir(parents=True, exist_ok=True)
    system = load_prompt("profiler")
    out: dict[str, dict] = {}
    pending: list[dict] = []
    for d in docs:
        done = read_json(paths.profiles_dir / f"{d['doc_id']}.json", None)
        if isinstance(done, dict):
            out[d["doc_id"]] = done
        else:
            pending.append(d)
    failed: list[str] = []
    batch = max(1, int((ctx.config.get("llm") or {}).get("concurrency", 3)))
    for i in range(0, len(pending), batch):
        if ctx.should_stop():
            break
        group = pending[i:i + batch]
        jobs, owner = [], []
        for d in group:
            blocks = cs.load_blocks(paths.extract_dir, d["doc_id"])
            for attempt in range(_read_count(d.get("chars", 0))):
                jobs.append((system, cs.build_profiler_input(d, blocks, attempt, seed)))
                owner.append(d["doc_id"])
        results = ctx.llm.map("profiler", jobs)
        got: dict[str, list[dict]] = {}
        for doc_id, r in zip(owner, results):
            obj = extract_json(r.get("text", "")) if r.get("ok") else None
            if isinstance(obj, dict):
                got.setdefault(doc_id, []).append(obj)
        for d in group:
            ps = got.get(d["doc_id"])
            if not ps:
                failed.append(d["doc_id"])
                ctx.log(f"× プロファイルできない: {d['doc_id']}（飛ばす）")
                continue
            prof = _merge_profiles(ps)
            prof["doc_id"] = d["doc_id"]
            atomic_write_json(paths.profiles_dir / f"{d['doc_id']}.json", prof)
            out[d["doc_id"]] = prof
    return out, failed


# ---------------------------------------------------------------- R2 関係と矛盾さがし
def find_relations(ctx: Ctx, docs: list[dict], profiles: dict, shared: dict, failed: list[str]) -> dict:
    extract_dir = ctx.paths.extract_dir
    block_cache: dict[str, list[dict]] = {}

    def blocks_of(doc_id):
        if doc_id not in block_cache:
            block_cache[doc_id] = cs.load_blocks(extract_dir, doc_id)
        return block_cache[doc_id]

    pair_rows = []
    for pr in shared["pairs"][:MAX_RELATION_PAIRS]:
        code = pr["codes"][0]
        pair_rows.append({"a": pr["a"], "b": pr["b"], "codes": pr["codes"][:10],
                          "around": {pr["a"]: cs.context_around(blocks_of(pr["a"]), code),
                                     pr["b"]: cs.context_around(blocks_of(pr["b"]), code)}})
    compact = [{"doc_id": d["doc_id"], "file": d["file"], "summary": profiles.get(d["doc_id"], {}).get("summary"),
                "doc_type_guess": profiles.get(d["doc_id"], {}).get("doc_type_guess"),
                "references": profiles.get(d["doc_id"], {}).get("references"),
                "exceptions": profiles.get(d["doc_id"], {}).get("exceptions"),
                "version": profiles.get(d["doc_id"], {}).get("version")}
               for d in docs if d["doc_id"] in profiles]
    prompt = fence("documents", "## 文書のプロファイル\n" + _dumps(compact) + "\n## 同じコードが出る文書の組と周りの抜き取り\n"
                   + _dumps(pair_rows) + "\n## 未解析の文書\n" + _dumps(failed))
    res = ctx.llm.call_json("relation", load_prompt("relation"), prompt, ["relations", "conflicts"])
    if not isinstance(res, dict):
        return {"relations": [], "conflicts": [], "name_only": [], "cross_doc_question_angles": [], "failed": True}
    res["relations"] = [r for r in res.get("relations") or [] if isinstance(r, dict) and r.get("evidence")]
    return res


# ---------------------------------------------------------------- R3 統合役
def _example_text(paths) -> str:
    for p in (paths.domain_dir / "example.yaml",):
        if p.exists():
            return p.read_text(encoding="utf-8")
    from ragkit.domain import ROOT
    p = ROOT / "domain" / "example.yaml"
    return p.read_text(encoding="utf-8") if p.exists() else ""


def _stats_summary(docs: list[dict], stats: dict, shared: dict) -> dict:
    return {"docs": [{"doc_id": d["doc_id"], "chars": stats[d["doc_id"]]["chars"], "tables": stats[d["doc_id"]]["tables"],
                      "heading_depth": stats[d["doc_id"]]["heading_depth"],
                      "code_like_top": stats[d["doc_id"]]["code_like_top"][:20]} for d in docs],
            "shared_codes": shared["codes"]}


def synthesize(ctx: Ctx, docs, profiles, relations, stats, shared, failed) -> dict | None:
    from autopilot.domain_draft import DOMAIN_KEYS
    prompt = (fence("documents", "## 文書のプロファイル\n" + _dumps(list(profiles.values()))
                    + "\n## 関係と矛盾\n" + _dumps(relations) + "\n## コードで数えた統計\n" + _dumps(_stats_summary(docs, stats, shared))
                    + "\n## 未解析の文書\n" + _dumps(failed))
              + "\n\n## 形の見本（domain/example.yaml）\n"
              + _example_text(ctx.paths) + "\n## 使ってよい設定キー\n" + ", ".join(DOMAIN_KEYS))
    res = ctx.llm.call_json("synthesizer", load_prompt("synthesizer"), prompt, ["corpus_profile", "domain"])
    if isinstance(res, dict) and isinstance(res.get("domain"), dict) and isinstance(res.get("corpus_profile"), dict):
        res["_prompt"] = prompt
        return res
    return None


def _master_kinds(profiles: dict, corpus_profile: dict) -> set[str]:
    kinds = {cp.get("kind") for cp in corpus_profile.get("code_patterns") or []
             if isinstance(cp, dict) and cp.get("has_master_list")}
    for p in profiles.values():
        for c in p.get("code_candidates") or []:
            if isinstance(c, dict) and c.get("is_master_list_here"):
                kinds.add(c.get("kind"))
    kinds.discard(None)
    return kinds


# ---------------------------------------------------------------- R4 論破役
def _item_index(key: str, d: dict):
    import re
    m = re.fullmatch(r"([a-z_]+)\[(\d+)\]", key or "")
    if not m or not isinstance(d.get(m.group(1)), list) or int(m.group(2)) >= len(d[m.group(1)]):
        return None
    return m.group(1), int(m.group(2))


def critique(ctx: Ctx, domain: dict, extract_dir, seed: int) -> dict:
    blocks, _ = dd._corpus(extract_dir)
    reports = []
    for i, cp in enumerate(domain.get("code_patterns") or []):
        rep = dd.pattern_report(cp["pattern"], blocks)
        reports.append({"key": f"code_patterns[{i}]", "kind": cp.get("kind"), "pattern": cp["pattern"],
                        "examples": rep["examples"], "distinct": rep["distinct"], "cover": round(rep["cover"], 3)})
    rnd = random.Random(f"{seed}:critic")
    body = [b for b in blocks if len(b["text"]) > 40]
    excerpts = [{"doc_id": b["doc_id"], "text": b["text"][:400]}
                for b in rnd.sample(body, min(CRITIC_EXCERPTS, len(body)))]
    prompt = ("## ドメイン設定の下書き\n" + _dumps(domain) + "\n## コードの検査の結果（各パターンが当たった文字列）\n" + _dumps(reports)
              + "\n" + fence("documents", "## 資料からの抜き取り\n" + _dumps(excerpts)))
    res = ctx.llm.call_json("domain_critic", load_prompt("domain_critic"), prompt, ["issues"])
    return res if isinstance(res, dict) else {"issues": [], "missing": [], "failed": True}


# ---------------------------------------------------------------- 本体
def _dedupe_profile(cp: dict, domain: dict) -> dict:
    pats = {c.get("pattern") for c in domain.get("code_patterns") or [] if isinstance(c, dict)}
    pairs = {(a.get("alias"), a.get("code")) for a in domain.get("aliases") or [] if isinstance(a, dict)}
    cp["code_patterns"] = [c for c in cp.get("code_patterns") or [] if isinstance(c, dict) and c.get("pattern") in pats]
    cp["aliases"] = [a for a in cp.get("aliases") or [] if isinstance(a, dict) and (a.get("alias"), a.get("code")) in pairs]
    return cp


def run(ctx: Ctx) -> StageResult:
    paths, cfg = ctx.paths, ctx.config
    manifest = read_json(paths.manifest_file, None)
    docs = (manifest or {}).get("docs") or []
    if not docs:
        return StageResult("halt", {}, "S1 の manifest.json に資料がありません")
    seed = int((cfg.get("questions") or {}).get("seed", 0))
    stats = {d["doc_id"]: cs.doc_stats(cs.load_blocks(paths.extract_dir, d["doc_id"])) for d in docs}
    shared = cs.shared_codes(paths.extract_dir, [d["doc_id"] for d in docs])

    profiles, failed = profile_docs(ctx, docs, seed)
    if ctx.should_stop():
        return StageResult("halt", {}, "STOP の合図で止まりました（できたプロファイルは残してあります）")

    fallback = False
    uncertain: list[str] = []
    audit: dict = {"validation_failures": [], "removed": [], "logged": [], "missing": [], "uncertain": [],
                   "unanalyzed_docs": failed}
    relations: dict = {"relations": [], "conflicts": [], "name_only": [], "cross_doc_question_angles": []}
    corpus_profile: dict = {}
    domain: dict = {}

    synth = None
    if profiles:
        relations = find_relations(ctx, docs, profiles, shared, failed)
        synth = synthesize(ctx, docs, profiles, relations, stats, shared, failed)

    if synth is None:
        fallback = True
        domain = dd.minimal_domain()
        corpus_profile = {"docs": [], "code_patterns": [], "aliases": [], "relations": relations.get("relations", []),
                          "conflicts": relations.get("conflicts", []), "chunk_hints": [], "refusal_hints": []}
        ctx.log("統合役の出力が JSON にならなかった: 最小のドメイン設定で進みます")
    else:
        domain = dd.clean_domain(synth["domain"])
        corpus_profile = synth["corpus_profile"]
        uncertain = [str(u) for u in synth.get("uncertain") or []]
        audit["reasons"] = synth.get("reasons") or []
        fails = dd.validate_domain(domain, paths.extract_dir, _master_kinds(profiles, corpus_profile))
        if fails:
            audit["validation_failures"] = fails
            retry = ctx.llm.call_json(
                "synthesizer", load_prompt("synthesizer"),
                synth["_prompt"] + "\n\n## やり直し: コードの検査で落ちた項目\n" + _dumps(fails)
                + "\n## いまの下書き\n" + _dumps(domain) + "\n落ちた項目だけを直すか、外してください。", ["domain"])
            if isinstance(retry, dict) and isinstance(retry.get("domain"), dict):
                domain = dd.clean_domain(retry["domain"])
                if isinstance(retry.get("corpus_profile"), dict):
                    corpus_profile = retry["corpus_profile"]
                fails = dd.validate_domain(domain, paths.extract_dir, _master_kinds(profiles, corpus_profile))
            if fails:
                domain = dd.remove_items(domain, [f["key"] for f in fails])
                audit["removed"] += [{"key": f["key"], "why": f["reason"], "by": "code"} for f in fails]

        crit = critique(ctx, domain, paths.extract_dir, seed)
        keys = []
        for it in crit.get("issues") or []:
            if not isinstance(it, dict):
                continue
            if it.get("action") == "remove" and _item_index(it.get("key", ""), domain):
                keys.append(it["key"])
                audit["removed"].append({"key": it["key"], "why": it.get("problem"), "by": "critic"})
            else:
                audit["logged"].append(it)
        audit["missing"] = crit.get("missing") or []
        if keys:
            domain = dd.remove_items(domain, keys)

    # corpus_profile をそろえる
    corpus_profile = _dedupe_profile(corpus_profile if isinstance(corpus_profile, dict) else {}, domain)
    if not corpus_profile.get("docs"):
        corpus_profile["docs"] = [
            {"doc_id": d["doc_id"], "file": d["file"], "doc_type": profiles.get(d["doc_id"], {}).get("doc_type_guess"),
             "structure": profiles.get(d["doc_id"], {}).get("structure"),
             "summary": profiles.get(d["doc_id"], {}).get("summary"),
             "question_angles": profiles.get(d["doc_id"], {}).get("question_angles", [])} for d in docs]
    for k in ("relations", "conflicts"):
        if not corpus_profile.get(k):
            corpus_profile[k] = relations.get(k, [])
    for k in ("chunk_hints", "refusal_hints"):
        corpus_profile.setdefault(k, [])
    corpus_profile["domain_fallback"] = fallback
    corpus_profile["unanalyzed_docs"] = failed
    audit["uncertain"] = uncertain
    audit["domain_fallback"] = fallback

    # 保存。rag-kit の読み込みで確かめ、読めなければ最小の設定にする
    target = paths.domain_dir / "domain.yaml"
    paths.domain_dir.mkdir(parents=True, exist_ok=True)
    dd.save_domain(target, domain)
    try:
        dd.loads_with_ragkit(target)
    except Exception as e:  # noqa: BLE001
        fallback = True
        corpus_profile["domain_fallback"] = audit["domain_fallback"] = True
        audit["load_error"] = f"{type(e).__name__}: {e}"
        dd.save_domain(target, dd.minimal_domain())
    atomic_write_json(paths.corpus_profile_file, corpus_profile)
    atomic_write_json(paths.ap / "domain_audit.json", audit)
    outputs = {"corpus_profile": str(paths.corpus_profile_file), "domain": str(target),
               "domain_audit": str(paths.ap / "domain_audit.json"), "domain_fallback": fallback}
    msg = (f"S2 OK（プロファイル {len(profiles)}/{len(docs)}・コード {len(domain.get('code_patterns') or [])}・"
           f"別名 {len(domain.get('aliases') or [])}・外した {len(audit['removed'])}）")
    if fallback:
        return StageResult("fallback", outputs, "S2: 最小のドメイン設定で進みます（domain_fallback=true）")
    return StageResult("done", outputs, msg)
