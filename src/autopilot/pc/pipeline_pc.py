"""段 P0〜P9 の通し(設計 2章・6章)。書くのは Sink(KB と 作業)だけ。LLM は P6・P7・P9 と pc-ask だけ。

作業フォルダ(work_root)の中:
  pc-kb.yaml       本人が直す設定(send_to_claude・kb_root・scope・profile)
  catalog.db       目録(名前・大きさ・日時だけ)
  texts/ texts.jsonl  伏せた後の文
  preview.md send_list.txt consent2.json  下見と同意 2
  cards.jsonl      カードの控え(元のハッシュで見分ける。quick で作った物は full でも使う)
  ingest/ data/ domain/ cardmap.json  pc-ask の検索
  done/<段>.json   済みの印(resume)
"""
from __future__ import annotations

import copy
import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable

import yaml

from . import catalog, consent, kbwrite, rules
from .known_folders import ScopeEntry, default_scope, refuse_reason
from .sink import Sink

PROFILES = {
    "quick": {"select": 300, "send": 150, "max_chars": 4000, "max_calls": 60, "eval_n": 10},
    "full": {"select": 2000, "send": 1200, "max_chars": 6000, "max_calls": 250, "eval_n": 30},
}
CORE_ORDER = ("who-i-am", "work", "interests", "rules", "now")

DEFAULT_PC_CFG = {
    "send_to_claude": False,
    "kb_root": "",
    "profile": "quick",
    "scope": {"include": [], "exclude": []},
}

PC_YAML_HEAD = (
    "# PC の KB の設定。send_to_claude を true に直すと、下見で見せた文を Claude(Anthropic)に送ります。\n"
    "# 送る前に、作業フォルダの preview.md と send_list.txt を読んでください。\n"
)


class BudgetStop(RuntimeError):
    """--max-calls・--max-minutes に届いた。きりの良い所で止める(resume で続き)。"""


class NoConsent(RuntimeError):
    pass


# ---------------------------------------------------------------- 回数の上限
class BudgetLLM:
    """LLMPool の前に置く。呼ぶ前に回数と時間を確かめる。"""

    def __init__(self, llm, max_calls: int | None, max_minutes: float | None, clock=time.time):
        self.llm, self.max_calls, self.max_minutes = llm, max_calls, max_minutes
        self.calls = 0
        self._clock = clock
        self._t0 = clock()
        self.models = getattr(llm, "models", None)

    def _check(self):
        if self.max_calls is not None and self.calls >= self.max_calls:
            raise BudgetStop(f"--max-calls {self.max_calls} に届いた")
        if self.max_minutes is not None and (self._clock() - self._t0) / 60 >= self.max_minutes:
            raise BudgetStop(f"--max-minutes {self.max_minutes} に届いた")
        self.calls += 1

    def call(self, role, system, prompt):
        self._check()
        return self.llm.call(role, system, prompt)

    def call_json(self, role, system, prompt, required):
        self._check()
        return self.llm.call_json(role, system, prompt, required)

    def as_llm(self, role):
        inner = self.llm.as_llm(role)

        def f(system, prompt):
            self._check()
            return inner(system, prompt)
        return f


# ---------------------------------------------------------------- 文脈
@dataclass
class PcCtx:
    work_root: Path
    kb_root: Path
    repo_root: Path
    sink: Sink
    cfg: dict
    ask: Callable[[str], str] = input
    out: Callable[[str], None] = print
    today: str = field(default_factory=lambda: date.today().isoformat())
    known: dict | None = None          # テスト用: default_scope の差し替え
    env: dict | None = None
    gdrive_roots: list | None = None

    @property
    def db(self) -> Path:
        return self.work_root / "catalog.db"


def default_work_root(env: dict) -> Path:
    base = env.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "pc-kb" / "default"


def default_kb_root(known: dict | None = None) -> Path:
    from .known_folders import known_folder
    docs = (known or {}).get("Documents") or known_folder("Documents") or Path.home() / "Documents"
    return Path(docs) / "my-kb"


def _is_within(child: Path, parent: Path) -> bool:
    return rules.is_within(child, parent)


WORK_MARK = ".pc-kb-work"
KB_MARK = ".pc-kb"


def _check_own_root(path: Path, mark: str, what: str) -> None:
    """この道具が作ったフォルダ(印がある)か、無い・空のフォルダだけを根にする。
    既存のフォルダ(ドキュメントなど)を根にすると、上書きや pc-clean で本人のファイルを消せてしまう(監査 P15)。"""
    from . import safe_fs
    if not path.exists():
        return
    if not path.is_dir():
        raise ValueError(f"{what}がフォルダではない: {path}")
    if (path / mark).exists():
        return
    for _ in safe_fs.walk(path):
        raise ValueError(f"{what}に、この道具の物でないファイルがある(空のフォルダか、新しい場所を選ぶ): {path}")


def _check_not_user_place(path: Path, env: dict | None, known: dict | None) -> None:
    """ホームそのもの・ドキュメントなどの既定の場所そのものは根にしない。"""
    home = Path((env or {}).get("USERPROFILE") or Path.home())
    bad = [home, *[Path(p) for p in (known or {}).values()]]
    for b in bad:
        if rules._key(path) == rules._key(b):
            raise ValueError(f"ホームやドキュメントそのものは根にしない: {path}")
    if path.parent == path:
        raise ValueError("ドライブの根は根にしない")


def open_ctx(work_root: Path, repo_root: Path, kb_root: Path | None = None, ask=input, out=print,
             known=None, env=None, gdrive_roots=None, today: str | None = None) -> PcCtx:
    """作業フォルダを開く(無ければ作る)。pc-kb.yaml を読み、無ければ既定で書く。"""
    work_root, repo_root = Path(work_root).absolute(), Path(repo_root).absolute()
    if _is_within(work_root, repo_root):
        raise ValueError("作業フォルダをリポジトリの中に置かない(相手のデータが道具に混ざる)")
    _check_not_user_place(work_root, env, known)
    _check_own_root(work_root, WORK_MARK, "作業フォルダ")
    wsink = Sink(work_root)
    if not wsink.exists(work_root / WORK_MARK):
        wsink.write_text(work_root / WORK_MARK, "pc-kb の作業フォルダ。pc-clean で消せます。\n")
    raw = wsink.read_text(work_root / "pc-kb.yaml")
    cfg = copy.deepcopy(DEFAULT_PC_CFG)
    if raw:
        cfg.update(yaml.safe_load(raw) or {})
    kb = Path(kb_root or cfg.get("kb_root") or default_kb_root(known)).absolute()
    if _is_within(kb, repo_root):
        raise ValueError("KB をリポジトリの中に置かない")
    if _is_within(kb, work_root) or _is_within(work_root, kb):
        raise ValueError("KB と作業フォルダは別の場所にする")
    _check_not_user_place(kb, env, known)
    _check_own_root(kb, KB_MARK, "KB の置き場")
    cfg["kb_root"] = str(kb)
    if not raw or kb_root:
        wsink.write_text(work_root / "pc-kb.yaml", PC_YAML_HEAD + yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False))
    sink = Sink(kb, work_root)
    if not sink.exists(kb / KB_MARK):
        sink.write_text(kb / KB_MARK, "pc-kb が作った KB。\n")
    return PcCtx(work_root=work_root, kb_root=kb, repo_root=repo_root, sink=sink, cfg=cfg, ask=ask, out=out,
                 known=known, env=env, gdrive_roots=gdrive_roots, today=today or date.today().isoformat())


def save_cfg(ctx: PcCtx) -> None:
    ctx.sink.write_text(ctx.work_root / "pc-kb.yaml",
                        PC_YAML_HEAD + yaml.safe_dump(ctx.cfg, allow_unicode=True, sort_keys=False))


def reload_cfg(ctx: PcCtx) -> dict:
    raw = ctx.sink.read_text(ctx.work_root / "pc-kb.yaml") or ""
    cfg = copy.deepcopy(DEFAULT_PC_CFG)
    cfg.update(yaml.safe_load(raw) or {})
    ctx.cfg = cfg
    return cfg


# ---------------------------------------------------------------- 済みの印
def _done_path(ctx, stage):
    return ctx.work_root / "done" / f"{stage}.json"


def is_done(ctx, stage, key: str) -> bool:
    raw = ctx.sink.read_text(_done_path(ctx, stage))
    return bool(raw) and json.loads(raw).get("key") == key


def mark_done(ctx, stage, key: str, **info) -> None:
    ctx.sink.write_text(_done_path(ctx, stage), json.dumps({"key": key, "at": datetime.now().isoformat(
        timespec="seconds"), **info}, ensure_ascii=False))


# ---------------------------------------------------------------- 範囲(P0)
def resolve_scope(ctx: PcCtx, add=(), drop=()) -> tuple[list[ScopeEntry], list[str]]:
    """既定の 5 か所 + 足す − 外す。断る物は理由を返す。"""
    entries = default_scope(ctx.known, ctx.env, ctx.gdrive_roots)
    home = Path((ctx.env or {}).get("USERPROFILE") or Path.home()) if ctx.env is not None else Path.home()
    refused: list[str] = []
    inc = list(ctx.cfg.get("scope", {}).get("include") or []) + [str(a) for a in add]
    exc = list(ctx.cfg.get("scope", {}).get("exclude") or []) + [str(d) for d in drop]
    for p in inc:
        real = Path(p).resolve()   # ジャンクションの先も含めて調べる(監査 P15)
        why = refuse_reason(Path(p), home) or refuse_reason(real, home)
        if not why:
            for part in (*Path(p).absolute().parts, *real.parts):
                kind = rules.dir_excluded(part)
                if kind:
                    why = f"除外の場所({kind})"
                    break
        if why:
            refused.append(f"{p}: {why}")
            continue
        if not Path(p).is_dir():
            refused.append(f"{p}: フォルダが無い")
            continue
        entries.append(ScopeEntry("足した場所", Path(p), True, True))
    out = []
    for e in entries:
        if any(_is_within(e.path, Path(d)) for d in exc):
            e = ScopeEntry(e.label, e.path, False, e.read_content, "外した")
        out.append(e)
    on = [e for e in out if e.default_on]
    kept = {rules._key(p) for p in _dedupe([e.path for e in on])}
    final, seen = [], set()
    for e in out:
        k = rules._key(e.path)
        if e.default_on and (k not in kept or k in seen):
            continue
        seen.add(k)
        final.append(e)
    ctx.cfg.setdefault("scope", {})["include"] = inc
    ctx.cfg["scope"]["exclude"] = exc
    return final, refused


def _dedupe(paths):
    from .known_folders import dedupe_roots
    return dedupe_roots(paths)


def skip_dir_for(ctx: PcCtx, exclude=()):
    return rules.make_skip_dir([ctx.kb_root, ctx.work_root, ctx.repo_root, *map(Path, exclude)])


def _no_read_for(ctx: PcCtx, on: list[ScopeEntry], refused: list[str]):
    """目録だけの場所の中で、本人が足したフォルダでない物は読まない。"""
    listed = [e.path for e in on if not e.read_content]
    picked = [Path(p) for p in ctx.cfg.get("scope", {}).get("include") or []
              if not any(r.startswith(f"{p}: ") for r in refused)]   # 断った物は数えない

    def no_read(path: Path) -> bool:
        return (any(_is_within(path, d) for d in listed)
                and not any(_is_within(path, a) for a in picked))

    return no_read


# ---------------------------------------------------------------- pc-scan(P0〜P5。LLM は 0 回)
def scan(ctx: PcCtx, add=(), drop=(), profile: str | None = None, include_review=(), skip_consent1=False) -> int:
    from . import extract_pc, preview, select
    profile = profile or ctx.cfg.get("profile") or "quick"
    lim = PROFILES[profile]
    entries, refused = resolve_scope(ctx, add, drop)
    on = [e for e in entries if e.default_on]
    ctx.out("読む範囲(手元で読むだけ。まだどこにも送りません):")
    for i, e in enumerate(entries, 1):
        mark = "読む" if e.default_on else "外す"
        ctx.out(f"  {i}. [{mark}] {e.label}: {e.path} {e.note}")
    for r in refused:
        ctx.out(f"  × 断った: {r}")
    ctx.out(f"書く場所: KB = {ctx.kb_root} / 作業 = {ctx.work_root}")
    if not on:
        ctx.out("読む場所がありません")
        return 2
    if not skip_consent1 and not consent.consent1(lambda q: ctx.ask(q)):
        ctx.out("取りやめました(何も読んでいません)")
        return 1
    ctx.cfg["profile"] = profile
    save_cfg(ctx)
    # P1 目録
    t0 = time.time()
    exclude = ctx.cfg.get("scope", {}).get("exclude") or []
    cat = catalog.build_catalog(ctx.sink, ctx.db, [(e.label, e.path) for e in on],
                                skip_dir=skip_dir_for(ctx, exclude), file_class=rules.file_class,
                                no_read=_no_read_for(ctx, on, refused))
    ctx.out(f"目録: {cat['n_files']} 件・外した {cat['n_excluded']} 件({cat['sec']} 秒)")
    # P2 候補
    rows, sstats = select.select_candidates(ctx.db, limit=lim["select"], include_review=include_review)
    # P3・P4 抜き出しと伏せ(古い texts は入れ直す)
    if ctx.sink.exists(ctx.work_root / "texts"):
        ctx.sink.rmtree(ctx.work_root / "texts")
    if ctx.sink.exists(ctx.work_root / "texts.jsonl"):
        ctx.sink.remove(ctx.work_root / "texts.jsonl")
    ex = extract_pc.run_extract(ctx.sink, ctx.work_root, rows, max_chars=lim["max_chars"])
    texts = read_texts_index(ctx)[: lim["send"]]
    # P5 下見
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect(Path(ctx.db).absolute().as_uri() + "?mode=ro", uri=True)) as con:
        by_ext = dict(con.execute("SELECT ext, count(*) FROM files GROUP BY ext ORDER BY 2 DESC").fetchall())
        review_names = [r[0] for r in con.execute("SELECT name FROM files WHERE cls='review' ORDER BY name")]
    excluded = dict(catalog.counts(ctx.db))
    excluded.update({k: v for k, v in (sstats or {}).items() if k != "n_selected" and isinstance(v, int)})
    excluded.update(ex.get("skipped") or {})
    samples = []
    for t in texts[:3]:
        samples.append((ctx.sink.read_text(ctx.work_root / "texts" / f"{t['tid']}.txt") or "")[:200])
    scan_info = {
        "scope": [(e.label, str(e.path)) for e in on],
        "top_folders": catalog.top_folders(ctx.db, 20),
        "by_ext": by_ext,
        "send": [{"path": t["path"], "chars": t.get("chars", 0)} for t in texts],
        "excluded": excluded,
        "review_names": review_names,
        "redactions": ex.get("redactions") or {},
        "samples": samples,
        "profile_limits": {k: v["send"] for k, v in PROFILES.items()},
    }
    preview.build_preview(ctx.sink, ctx.work_root, scan_info)
    mark_done(ctx, "scan", profile, n_send=len(texts), catalog=cat["n_files"])
    _write_scan_report(ctx, cat, sstats, ex, len(texts))
    ctx.out(f"下見: {ctx.work_root / 'preview.md'}")
    ctx.out(f"送る一覧: {ctx.work_root / 'send_list.txt'}(送りたくない行は消して保存)")
    ctx.out(f"送ってよければ {ctx.work_root / 'pc-kb.yaml'} の send_to_claude を true に直し、pc-build で はい")
    return 0


def _write_scan_report(ctx, cat, sstats, ex, n_send) -> None:
    lines = ["# 読んだ数・外した数・伏せた数", "",
             f"- 目録: {cat['n_files']} 件(フォルダ {cat['n_folders']})",
             f"- 名前で外した: {cat['n_excluded']} 件",
             f"- 送る候補: {n_send} 件", "", "## 外した理由(数)"]
    for k, v in sorted({**(sstats or {}), **(ex.get('skipped') or {})}.items()):
        if isinstance(v, int):
            lines.append(f"- {k}: {v}")
    lines += ["", "## 伏せた数"]
    for k, v in sorted((ex.get("redactions") or {}).items()):
        lines.append(f"- {k}: {v}")
    ctx.sink.write_text(ctx.kb_root / "_meta" / "scan_report.md", "\n".join(lines) + "\n")


def read_texts_index(ctx) -> list[dict]:
    raw = ctx.sink.read_text(ctx.work_root / "texts.jsonl") or ""
    return [json.loads(x) for x in raw.splitlines() if x.strip()]


# ---------------------------------------------------------------- pc-build(P6〜P9)
def _norm_path(p: str) -> str:
    return str(p).replace("\\", "/").strip().lower()


def send_items(ctx) -> list[dict]:
    """送る一覧(本人が行を消せる)に残っている文だけ。"""
    keep = {_norm_path(x) for x in consent.read_send_list(ctx.sink, ctx.work_root)}
    out = []
    for t in read_texts_index(ctx):
        if _norm_path(t["path"]) in keep:
            text = ctx.sink.read_text(ctx.work_root / "texts" / f"{t['tid']}.txt") or ""
            out.append({**t, "text": text})
    return out


def _by_me_hint(t: dict, top_author: str | None, docs_root: Path | None) -> str:
    kind = t.get("kind")
    if kind in ("docx", "pptx", "xlsx"):
        if t.get("author") and top_author and t["author"] == top_author:
            return "yes"
        return "unknown" if not t.get("author") else "no"
    if kind == "pdf":
        return "no"
    return "unknown"


def _load_card_cache(ctx) -> list[dict]:
    raw = ctx.sink.read_text(ctx.work_root / "cards.jsonl") or ""
    return [json.loads(x) for x in raw.splitlines() if x.strip()]


def _save_card_cache(ctx, rows) -> None:
    ctx.sink.write_text(ctx.work_root / "cards.jsonl",
                        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))


def build(ctx: PcCtx, llm, profile: str | None = None, max_calls: int | None = None,
          max_minutes: float | None = None, user_questions=(), yes: bool = False) -> int:
    from . import cards as cardmod
    from . import ask_pc, evalq, synth, voice
    reload_cfg(ctx)
    profile = profile or ctx.cfg.get("profile") or "quick"
    lim = PROFILES[profile]
    if not is_done(ctx, "scan", profile):
        if profile == "full" and is_done(ctx, "scan", "quick"):
            ctx.out("full の下見を作り直します(範囲の同意は済み)。送る一覧が変わるので、もう一度 はい を聞きます")
            rc = scan(ctx, profile="full", skip_consent1=True)
            if rc != 0:
                return rc
            reload_cfg(ctx)
        else:
            ctx.out("先に pc-scan をしてください(下見がありません)")
            return 2
    # 同意 2(--yes は効かない)
    if not consent.consent2_valid(ctx.sink, ctx.work_root, ctx.cfg):
        if not ctx.cfg.get("send_to_claude"):
            ctx.out(f"同意がありません。{ctx.work_root / 'pc-kb.yaml'} の send_to_claude を true に直してから、"
                    "もう一度。LLM は 1 回も呼んでいません")
            return 2
        ok = consent.grant_consent2(ctx.sink, ctx.work_root, ctx.cfg, lambda q: ctx.ask(q), yes=yes)
        if not ok:
            ctx.out("取りやめました。LLM は 1 回も呼んでいません")
            return 2
    budget = BudgetLLM(llm, max_calls if max_calls is not None else lim["max_calls"], max_minutes)
    t0 = time.time()
    try:
        rc = _build_inner(ctx, budget, profile, lim, user_questions, cardmod, synth, voice, ask_pc, evalq)
    except BudgetStop as e:
        ctx.out(f"止まりました: {e}。同じコマンドに --resume を付けると続きから進みます")
        _write_run(ctx, profile, budget.calls, time.time() - t0, status="stopped")
        return 2
    _write_run(ctx, profile, budget.calls, time.time() - t0, status="done" if rc == 0 else "halt")
    return rc


def _write_run(ctx, profile, calls, sec, status) -> None:
    prev = json.loads(ctx.sink.read_text(ctx.kb_root / "_meta" / "run.json") or "{}")
    n_cards = len(_load_card_cache(ctx))
    run = {"profile": profile, "status": status, "calls": calls, "calls_total": prev.get("calls_total", 0) + calls,
           "sec": round(sec, 1), "cards": n_cards, "at": datetime.now().isoformat(timespec="seconds")}
    ctx.sink.write_text(ctx.kb_root / "_meta" / "run.json", json.dumps(run, ensure_ascii=False, indent=1))


def _build_inner(ctx, llm, profile, lim, user_questions, cardmod, synth, voice, ask_pc, evalq) -> int:
    items = send_items(ctx)
    if not items:
        ctx.out("送る文書がありません(send_list.txt が空)")
        return 2
    authors = [t.get("author") for t in items if t.get("author")]
    top_author = max(set(authors), key=authors.count) if authors else None
    for t in items:
        t["by_me_hint"] = _by_me_hint(t, top_author, None)
        t["mtime"] = datetime.fromtimestamp(int(t.get("mtime_ns", 0)) / 1e9).date().isoformat()
    send_key = consent.send_list_hash(ctx.sink, ctx.work_root)

    # P6 カード(元のハッシュで控えを使い回す。束ごとに保存するので途中で止めても続きから)
    cache = _load_card_cache(ctx)
    done_sha = {c["sha256"] for c in cache}
    todo = [t for t in items if t["sha256"] not in done_sha]
    ctx.out(f"カード: 済み {len(items) - len(todo)} 件・残り {len(todo)} 件")
    for batch in cardmod.batch_items(todo):
        got, _ = cardmod.make_cards(llm, batch, today=ctx.today)
        by_src = {}
        for c in got:
            by_src.setdefault(c["src"], []).append(c)
        n = len(cache)
        for t in batch:
            made = by_src.get(t["tid"], [])
            for c in made[:2]:
                n += 1
                cache.append({**c, "id": f"c-{n:04d}", "sha256": t["sha256"]})
            if not made:   # カードにしない(様式だけなど)も、作り直さないように印を残す
                cache.append({"id": None, "sha256": t["sha256"], "skip": True, "src": t["tid"]})
        _save_card_cache(ctx, cache)
        ctx.out(f"  {sum(1 for c in cache if c.get('id'))} 枚")
    live_sha = {t["sha256"] for t in items}
    cards = [c for c in cache if c.get("id") and c["sha256"] in live_sha]
    if not cards:
        ctx.out("カードが 1 枚もできませんでした")
        return 2
    _write_cards(ctx, cards)

    # P7 芯・文の見本・索引・聞くこと
    key7 = f"{profile}:{send_key}:{len(cards)}"
    if not is_done(ctx, "P7", key7):
        core, cstats = synth.build_core(llm, cards, ctx.today)
        for name, md in core.items():
            ctx.sink.write_text(ctx.kb_root / "core" / f"{name}.md", md)
        texts = {**{t["tid"]: t["text"] for t in items}, **{t["path"]: t["text"] for t in items}}
        tid_of = {c["id"]: c["src"] for c in cards}
        vc = voice.voice_candidates(cards, texts)
        vmd, vstats = voice.build_voice(llm, vc)
        ctx.sink.write_text(ctx.kb_root / "core" / "writing-voice.md", vmd)
        imd, _ = synth.build_index(llm, cards)
        ctx.sink.write_text(ctx.kb_root / "index.md", imd)
        extra = [voice.VOICE_REQUEST] if vstats.get("missing") else []
        qmd, _ = synth.build_open_questions(llm, cards, cstats.get("unknowns") or [], extra)
        ctx.sink.write_text(ctx.kb_root / "maps" / "open-questions.md", qmd)
        mark_done(ctx, "P7", key7, tids=len(tid_of))

    # P8 取り込み
    core_text = "\n\n".join(ctx.sink.read_text(ctx.kb_root / "core" / f"{n}.md") or ""
                            for n in (*CORE_ORDER, "writing-voice"))
    key8 = f"{key7}:{hashlib.sha256(core_text.encode()).hexdigest()[:12]}"
    if not is_done(ctx, "P8", key8):
        ask_pc.prepare_ask(ctx.sink, ctx.work_root, ctx.kb_root, core_text, cards)
        mark_done(ctx, "P8", key8)

    # P9 評価
    if not is_done(ctx, "P9", key8):
        qs = evalq.make_questions(llm, cards, lim["eval_n"])
        qs = evalq.add_user_questions(qs, list(user_questions))
        res = evalq.run_eval([q for q in qs if q.get("kind") != "user"],
                             lambda q: ask_pc.ask(ctx.work_root, q, llm), llm)
        evalq.write_report(ctx.sink, ctx.kb_root, qs, res)
        mark_done(ctx, "P9", key8, hit_rate=res.get("hit_rate"), passed=res.get("pass"))
        ctx.out(f"評価: 当たり {res.get('hit_rate')}・出典 {res.get('cite_rate')}・"
                f"{'合格' if res.get('pass') else '不合格(full で足すか、本人が直す)'}")
    ctx.out(f"できました: {ctx.kb_root}")
    return 0


def _write_cards(ctx, cards: list[dict]) -> None:
    raw = ctx.sink.read_text(ctx.kb_root / "_meta" / "manifest.jsonl") or ""
    have = {json.loads(x)["id"]: json.loads(x) for x in raw.splitlines() if x.strip()}
    rows = []
    for c in cards:
        seq = int(c["id"].split("-")[1])
        if c["id"] in have and have[c["id"]].get("file"):
            fname = have[c["id"]]["file"]
        else:
            fname = kbwrite.write_card(ctx.sink, ctx.kb_root, c, seq).name
        kbwrite.write_ingest_copy(ctx.sink, ctx.work_root, c, seq)
        rows.append({"id": c["id"], "source": c.get("source"), "sha256": c.get("sha256"),
                     "source_mtime": c.get("source_mtime"), "file": fname})
    kbwrite.write_manifest(ctx.sink, ctx.kb_root, rows)
    ctx.sink.write_text(ctx.kb_root / "maps" / "timeline.md", kbwrite.render_timeline(cards))
    folders = catalog.top_folders(ctx.db, 50) if ctx.sink.exists(ctx.db) else []
    ctx.sink.write_text(ctx.kb_root / "maps" / "folders.md",
                        "# どこに何があるか(目録から・上位 50)\n\n" +
                        "".join(f"- {p}({n} 件)\n" for p, n in folders))
    scope = [lbl for lbl, _ in (json.loads(_meta(ctx, "roots") or "[]"))]
    kbwrite.write_skeleton(ctx.sink, ctx.kb_root, {"created": ctx.today, "scope": scope})


def _meta(ctx, k):
    import sqlite3
    from contextlib import closing
    if not ctx.sink.exists(ctx.db):
        return None
    with closing(sqlite3.connect(Path(ctx.db).absolute().as_uri() + "?mode=ro", uri=True)) as con:
        r = con.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
    return r[0] if r else None


# ---------------------------------------------------------------- pc-verify・pc-clean
def verify(ctx: PcCtx) -> int:
    if not ctx.sink.exists(ctx.db):
        ctx.out("目録がありません(先に pc-scan)")
        return 2
    exclude = ctx.cfg.get("scope", {}).get("exclude") or []
    r = catalog.verify(ctx.sink, ctx.db, rewalk=True, skip_dir=skip_dir_for(ctx, exclude),
                       file_class=rules.file_class)
    n = len(r["changed"]) + len(r["removed"]) + len(r["added"])
    ctx.out(f"確かめた {r['n_checked']} 件: 変更 {n} 件"
            f"(変わった {len(r['changed'])}・無くなった {len(r['removed'])}・増えた {len(r['added'])})")
    for k in ("changed", "removed", "added"):
        for p in r[k][:50]:
            ctx.out(f"  {k}: {p}")
    if n:
        ctx.out("(作業の間にあなたが自分で直したファイルも、ここに出ます)")
    return 0


def _size(path: Path) -> int:
    from . import safe_fs
    return sum(fi.size for fi in safe_fs.walk(path)) if path.exists() else 0


def clean(ctx: PcCtx) -> int:
    mb = _size(ctx.work_root) / 1e6
    ctx.out(f"作業フォルダ: {ctx.work_root}({mb:.1f} MB)。KB({ctx.kb_root})は消しません")
    if not ctx.sink.exists(ctx.work_root / WORK_MARK):
        ctx.out("この道具の作業フォルダの印が無いので、消しません")
        return 2
    ans = ctx.ask("作業フォルダを消しますか? はい/いいえ: ").strip()
    if ans != "はい":
        ctx.out("消しませんでした")
        return 0
    ctx.sink.rmtree(ctx.work_root, allow_root=True)
    ctx.out("消しました")
    return 0
