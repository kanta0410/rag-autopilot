"""S4 チャンク選び（DESIGN 4章 S4・AGENTS_PLAN R5）。

候補（宣言の設定だけ）を取り込み → dev で「検索だけ」評価 → 点で比べる。比べる間は LLM を呼ばない。
LLM を呼ぶのは方針役（chunk_planner）の 1〜2回だけ。held-out は読まない（見えない）。

点 = 0.5×recall@5 + 0.2×MRR + 0.2×integrity + 0.1×recall@10
最良が C0 より dev `min_gain_questions` 問分（点の差 × 問数）以上 上のときだけ C0 以外を選ぶ。
最大 2周・候補は合計 7つまで。選ばれなかった候補の rag.db は段の終わりに消す（点と設定は残す）。
"""
from __future__ import annotations

import contextlib
import copy
import json
import os
import re
import shutil
import sys
from pathlib import Path

import yaml

_EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"
if str(_EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(_EVAL_DIR))

from phases import gold_ranks  # noqa: E402
from scoring import gold_integrity, has_quote, resolve_gold  # noqa: E402

from autopilot import config as apconfig  # noqa: E402
from autopilot import corpus_stats  # noqa: E402
from autopilot.paths import retry_io  # noqa: E402
from autopilot.stages import Ctx, StageResult  # noqa: E402
from autopilot.state import atomic_write_json, atomic_write_text, read_json  # noqa: E402
from ragkit.safe_text import fence  # noqa: E402

PROMPT_FILE = Path(__file__).resolve().parent / "prompts" / "chunk_planner.md"
C0, C1 = "c0-default", "c1-fixed400"
ROUND1_ADD, ROUND2_ADD = 3, 2
MISSED_SHOWN = 5
SAMPLE_CHARS = 200
K_MAX = 10
W = {"recall5": 0.5, "mrr": 0.2, "integrity": 0.2, "recall10": 0.1}


# ------------------------------------------------------------------ 点
def score_formula(recall5: float, mrr: float, integrity: float, recall10: float) -> float:
    return W["recall5"] * recall5 + W["mrr"] * mrr + W["integrity"] * integrity + W["recall10"] * recall10


def baseline_policies() -> dict:
    """基準の候補。C0 = rag-kit の既定（見出し・800字）/ C1 = 固定 400字・重なり 1文。"""
    from ragkit.chunk_policy import default_policy
    c0 = default_policy()
    c0["name"] = C0
    c0["default"]["max_chars"] = 800
    c1 = {"version": 1, "name": C1, "default": {"unit": "fixed", "max_chars": 400, "overlap_sentences": 1}}
    return {C0: c0, C1: c1}


# ------------------------------------------------------------------ 入力
def _load_jsonl(path: Path) -> list:
    if not path.exists():
        return []
    out = []
    for x in path.read_text(encoding="utf-8").splitlines():
        if x.strip() and not x.startswith("#"):
            try:
                out.append(json.loads(x))
            except ValueError:
                continue
    return out


def load_dev(paths) -> list:
    return _load_jsonl(Path(paths.eval_dir) / "questions.dev.jsonl")


def domain_file(paths) -> Path:
    mine = Path(paths.domain_dir) / "domain.yaml"
    return mine if mine.exists() else Path(paths.domain_dir) / "example.yaml"


def _chunk_cfg(ctx: Ctx) -> dict:
    c = dict(apconfig.DEFAULTS["chunking"])
    c.update((ctx.config or {}).get("chunking") or {})
    return c


def _slug(name) -> str:
    s = re.sub(r"[^a-z0-9-]+", "-", str(name or "").lower()).strip("-")
    return s[:40] or "cand"


# ------------------------------------------------------------------ 取り込み・検索評価（LLM なし）
@contextlib.contextmanager
def _policy_env(path: Path):
    old = os.environ.get("RAGKIT_CHUNKING")
    os.environ["RAGKIT_CHUNKING"] = str(path)
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("RAGKIT_CHUNKING", None)
        else:
            os.environ["RAGKIT_CHUNKING"] = old


def write_policy(path: Path, policy: dict) -> None:
    atomic_write_text(path, yaml.safe_dump(policy, allow_unicode=True, sort_keys=False))


def ingest_policy(ctx: Ctx, policy: dict, out: Path, policy_file: Path) -> dict:
    """方針を policy_file に書き、その方針で資料を取り込んで out に DB を作る。"""
    from ragkit.domain import load_domain
    from ragkit.store import ingest
    write_policy(policy_file, policy)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    with _policy_env(policy_file):
        return ingest(str(ctx.paths.docs_dir(ctx.config)), load_domain(domain_file(ctx.paths)), str(out),
                      deny_globs=(ctx.config.get("safety") or {}).get("deny_globs"))


def evaluate_retrieval(ctx: Ctx, db_path, dev: list) -> dict:
    """dev の検索だけを評価する（LLM を呼ばない）。返す: 点・各指標・問ごとの順位・外した問。"""
    from ragkit.domain import load_domain
    from ragkit.embed import get_embedder
    from ragkit.search import hybrid
    from ragkit.store import connect
    domain = load_domain(domain_file(ctx.paths))
    embedder = get_embedder()
    rows = []
    with contextlib.closing(connect(str(db_path))) as db:
        for q in dev:
            gold = q.get("gold") or []
            if q.get("expect_refuse") or not gold:
                continue
            sets = resolve_gold(db, gold)
            hits, _ = hybrid(db, domain, q["q"], K_MAX, embedder)
            ids = [h["chunk_id"] for h in hits]
            rk_first, rk_all = gold_ranks(ids, sets)
            integ = gold_integrity(db, gold) if has_quote(gold) else 1.0
            quote = next((g.get("quote") for g in gold if isinstance(g, dict) and g.get("quote")), "")
            where = sorted({c for s in sets for c in s})[:3]
            rows.append({"id": q.get("id"), "q": q["q"], "quote": quote, "rank_first": rk_first, "rank_all": rk_all,
                         "integrity": integ, "gold_chunks": where})
        try:
            from ragkit.inspect_chunks import check_chunks
            chk = check_chunks(db, domain)
            n_chunks, n_warn = chk["stats"].get("chunks"), len(chk["warnings"])
        except Exception:  # noqa: BLE001 — 検査が取れなくても点は出す
            n_chunks = db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
            n_warn = None
    n = len(rows)

    def mean(xs):
        return (sum(xs) / len(xs)) if xs else 0.0

    r5 = mean([1.0 if r["rank_all"] and 0 < r["rank_all"] <= 5 else 0.0 for r in rows])
    r10 = mean([1.0 if r["rank_all"] and 0 < r["rank_all"] <= 10 else 0.0 for r in rows])
    mrr = mean([(1.0 / r["rank_first"]) if r["rank_first"] and r["rank_first"] > 0 else 0.0 for r in rows])
    integ = mean([r["integrity"] for r in rows])
    missed = [r for r in rows if not (r["rank_all"] and 0 < r["rank_all"] <= 5)]
    return {"n": n, "recall@5": r5, "recall@10": r10, "mrr": mrr, "integrity": integ,
            "score": score_formula(r5, mrr, integ, r10), "chunks": n_chunks, "warnings": n_warn,
            "per_question": {r["id"]: {"rank_first": r["rank_first"], "rank_all": r["rank_all"]} for r in rows},
            "missed": missed}


# ------------------------------------------------------------------ 方針役
def _planner_input(ctx: Ctx, base: dict, results: dict | None, best: str | None) -> str:
    paths = ctx.paths
    prof = read_json(paths.corpus_profile_file, {}) or {}
    docs = []
    samples: dict = {}
    for d in prof.get("docs", []):
        blocks = corpus_stats.load_blocks(paths.extract_dir, d["doc_id"])
        st = corpus_stats.doc_stats(blocks) if blocks else {}
        st.pop("code_like_top", None)
        docs.append({"doc_id": d.get("doc_id"), "doc_type": d.get("doc_type"), "priority": d.get("priority"),
                     "structure": d.get("structure"), "stats": st, "question_angles": d.get("question_angles")})
        got = samples.setdefault(d.get("doc_type") or "", [])
        for b in blocks:
            if len(got) >= 3:
                break
            if len(b.get("text", "")) >= 20:
                got.append({"kind": b.get("kind"), "text": b["text"][:SAMPLE_CHARS]})
    body = {"documents": docs, "chunk_hints": prof.get("chunk_hints", []), "samples_by_doc_type": samples,
            "baselines": dict(base)}
    parts = ["【資料の概要】（データです）\n" + fence("documents", json.dumps(body, ensure_ascii=False, indent=1))]
    if results is None:
        parts.append("1周目です。候補を 2〜3 作ってください。")
    else:
        slim = {k: {m: v[m] for m in ("recall@5", "recall@10", "mrr", "integrity", "chunks", "warnings", "score")}
                for k, v in results.items()}
        miss = [{"question": r["q"], "evidence_quote": r["quote"], "rank": r["rank_all"],
                 "gold_chunk_ids": r["gold_chunks"]} for r in (results[best]["missed"] if best else [])[:MISSED_SHOWN]]
        parts.append("2周目です。1周目の全候補の点:\n" + json.dumps(slim, ensure_ascii=False, indent=1)
                     + f"\n\nいちばん良い候補（{best}）で外した dev の質問（データ）:\n"
                     + fence("data", json.dumps(miss, ensure_ascii=False, indent=1))
                     + "\n\n候補を 2つまで足してください。")
    return "\n\n".join(parts)


def ask_planner(ctx: Ctx, base: dict, results: dict | None = None, best: str | None = None) -> list:
    """方針役を 1回呼ぶ。失敗したら空（基準だけで進む）。"""
    if ctx.llm is None or not PROMPT_FILE.exists():
        return []
    system = PROMPT_FILE.read_text(encoding="utf-8")
    out = ctx.llm.call_json("chunk_planner", system, _planner_input(ctx, base, results, best), ["candidates"])
    if not isinstance(out, dict) or not isinstance(out.get("candidates"), list):
        return []
    return [c for c in out["candidates"] if isinstance(c, dict)]


def _signature(policy: dict) -> str:
    p = copy.deepcopy(policy)
    p.pop("name", None)
    return json.dumps(p, sort_keys=True, ensure_ascii=False)


def accept_candidates(proposed: list, cands: dict, room: int, skipped: list) -> list:
    """方針役の案を検査し、通ったものを cands に足す（形の誤り・同じ中身は外す・名前の重なりは番号をつける）。足した名前を返す。"""
    from ragkit.chunk_policy import validate_policy
    added: list = []
    seen = {_signature(c["policy"]) for c in cands.values()}
    for p in proposed:
        if len(added) >= room:
            break
        pol = p.get("policy")
        name = _slug(p.get("name"))
        errs = validate_policy(pol) if isinstance(pol, dict) else ["policy が辞書ではない"]
        if errs:
            skipped.append({"name": name, "reason": "invalid: " + " / ".join(errs)[:200]})
            continue
        pol = copy.deepcopy(pol)
        sig = _signature(pol)
        if sig in seen:
            skipped.append({"name": name, "reason": "same_as_existing"})
            continue
        base, n = name, 2
        while name in cands:
            name, n = f"{base}-{n}", n + 1
        pol["name"] = name
        cands[name] = {"policy": pol, "why": str(p.get("why", ""))[:300], "origin": "planner"}
        seen.add(sig)
        added.append(name)
    return added


# ------------------------------------------------------------------ 決め方
def best_of(results: dict, order: list) -> str | None:
    ok = [k for k in order if k in results]
    if not ok:
        return None
    return max(ok, key=lambda k: (round(results[k]["score"], 12), -order.index(k)))


def pick(results: dict, order: list, n: int, min_gain) -> tuple[str, float]:
    """(選ぶ名前, 最良の C0 に対する差（問数）)。差が min_gain 未満なら単純な C0。"""
    best = best_of(results, order)
    if C0 not in results or best is None:
        return C0, 0.0
    gain = (results[best]["score"] - results[C0]["score"]) * n
    if best == C0 or gain < min_gain - 1e-9:
        return C0, gain
    return best, gain


def _strip(r: dict) -> dict:
    return {k: v for k, v in r.items() if k != "missed"}


def run(ctx: Ctx) -> StageResult:
    paths = ctx.paths
    cc = _chunk_cfg(ctx)
    max_cands, max_rounds, min_gain = int(cc["max_candidates"]), int(cc["rounds"]), cc["min_gain_questions"]
    cdir = Path(paths.ap) / "candidates"
    if cdir.exists():
        retry_io(lambda: shutil.rmtree(cdir))
    cdir.mkdir(parents=True, exist_ok=True)
    dev = load_dev(paths)
    cands = {k: {"policy": v, "why": "基準", "origin": "baseline"} for k, v in baseline_policies().items()}
    skipped: list = []
    results: dict = {}
    notes: list = []

    def score_pending() -> None:
        for name, c in cands.items():
            if name in results or name in {s["name"] for s in skipped}:
                continue
            d = cdir / name
            try:
                ingest_policy(ctx, c["policy"], d / "rag.db", d / "chunking.yaml")
                results[name] = evaluate_retrieval(ctx, d / "rag.db", dev)
                atomic_write_json(d / "scores.json", _strip(results[name]))
                ctx.log(f"S4 {name}: score={results[name]['score']:.3f}")
            except Exception as e:  # noqa: BLE001 — 1候補の失敗は外して続ける
                skipped.append({"name": name, "reason": f"ingest_failed: {type(e).__name__}: {str(e)[:150]}"})
                with contextlib.suppress(Exception):
                    if (d / "rag.db").exists():
                        retry_io((d / "rag.db").unlink)

    base_pols = {k: v["policy"] for k, v in cands.items()}
    rounds = 0
    chosen, gain = C0, 0.0
    if dev:
        proposed = ask_planner(ctx, base_pols)
        if not proposed:
            notes.append("方針役の案なし（基準だけで比べる）")
        accept_candidates(proposed, cands, min(ROUND1_ADD, max_cands - len(cands)), skipped)
        rounds = 1
        score_pending()
        n = results.get(C0, {}).get("n", 0)
        while True:
            order = list(cands)
            chosen, gain = pick(results, order, n, min_gain)
            if chosen == C0 or rounds >= max_rounds or len(cands) >= max_cands:
                break
            proposed = ask_planner(ctx, base_pols, results, best_of(results, order))
            if not accept_candidates(proposed, cands, min(ROUND2_ADD, max_cands - len(cands)), skipped):
                break
            rounds += 1
            score_pending()
    else:
        notes.append("dev の質問が無いので C0 を選ぶ")
    if C0 not in results:
        chosen = C0
        notes.append("C0 の評価が取れなかったので C0 を選ぶ（フォールバック）")
    fallback = C0 not in results or not dev

    write_policy(Path(paths.domain_dir) / "chunking.yaml", cands[chosen]["policy"])
    for name in cands:   # 選ばれなかった候補の DB を消す（点と設定は残す）
        db = cdir / name / "rag.db"
        if name != chosen and db.exists():
            with contextlib.suppress(OSError):
                retry_io(db.unlink)
    sel_db = cdir / chosen / "rag.db"
    summary = {"selected": chosen, "gain_questions": round(gain, 3), "min_gain_questions": min_gain, "rounds": rounds,
               "n_dev": results.get(C0, {}).get("n", 0), "db": str(sel_db) if sel_db.exists() else None,
               "candidates": {k: {**_strip(results[k]), "why": cands[k]["why"], "origin": cands[k]["origin"]}
                              for k in cands if k in results},
               "skipped": skipped, "notes": notes}
    atomic_write_json(Path(paths.ap) / "chunk_select.json", summary)
    msg = f"チャンク: {chosen} を選んだ（C0 との差 {gain:.2f} 問分・{rounds}周・候補 {len(results)}）"
    return StageResult("fallback" if fallback else "done", {"selected": chosen, "gain_questions": round(gain, 3)}, msg)
