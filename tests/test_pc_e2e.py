"""通し(設計 6章 test_pc_e2e・作業表 P13)。偽の LLM で scan → build → ask → verify。本物の PC は使わない。

確かめること:
- 作りものの家の全ファイルの ハッシュ・大きさ・更新日時・件数が、通しの前後で 1つも変わらない(読むだけ)
- 書いたのは KB と 作業 の中だけ(tmp の親を丸ごと比べる)
- 除外の物(.ssh・.env・鍵・パスワード・ブラウザ・メール・AppData・ほかの利用者)は、開かれず・送る一覧にも・カードにも出ない
- 同意: yaml が false なら LLM 0 回。true でも はい が無ければ 0 回
- --max-calls で止まり、--resume で続き(作ったカードは作り直さない)
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from conftest import FakeLLM
from make_pc_home import make_pc_home, snapshot

from autopilot import cli_pc
from autopilot.llm_pool import FakeLLMPool
from autopilot.pc import safe_fs


def _script():
    def card(system, prompt):
        out = []
        for tid in dict.fromkeys(re.findall(r'tid="(t\d+)"', prompt)):
            out.append({"src": tid, "title": f"文書 {tid} の要点", "topic": ["仕事/会議"], "kind": "decision",
                        "by_me": "yes", "confidence": "mid", "points": [f"{tid} では週に一度、数字を見直す"],
                        "about_me": ["小さく試してから広げる、と書いてある"], "quotes": ["小さく試してから広げる"]})
        return {"cards": out}

    def core(system, prompt):
        ids = re.findall(r"c-\d{4}", prompt) or ["c-0001"]
        return {"markdown": f"# 芯\n- 週に一度、数字を見直すと書いてある [{ids[0]}]\n", "unknowns": ["休日の過ごし方"]}

    def voice(system, prompt):
        return {"picks": [{"index": 0, "type": "メモ"}], "features": ["短い文", "です・ます", "数字", "順番", "試す"]}

    def index(system, prompt):
        ids = list(dict.fromkeys(re.findall(r"c-\d{4}", prompt)))
        return {"topics": [{"name": "仕事", "card_ids": ids[:3]}, {"name": "進め方", "card_ids": ids[3:6]}]}

    def questions(system, prompt):
        return {"questions": [f"問い {i}" for i in range(10)]}

    def ev(system, prompt):
        ids = list(dict.fromkeys(re.findall(r"c-\d{4}", prompt))) or ["c-0001"]
        qs = [{"q": "週に一度、何を見直す?", "card_id": ids[0], "kind": "fact"},
              {"q": "火星の首都は?", "card_id": None, "kind": "refuse"}]
        # dict に "ok" があると FakeLLMPool が返事の包みとして扱うので、JSON の文字列で返す
        return json.dumps({"questions": qs, "ok": True, "reason": "合っている"}, ensure_ascii=False)

    return {"pc_card": card, "pc_core": core, "pc_voice": voice, "pc_index": index, "pc_questions": questions,
            "pc_eval": ev, "answerer": FakeLLM()}


@pytest.fixture()
def world(tmp_path):
    r = make_pc_home(tmp_path / "pc")
    known = {"Documents": r["documents"], "Desktop": r["desktop"], "Downloads": r["downloads"]}
    env = {"USERPROFILE": str(r["home"]), "OneDriveConsumer": str(r["onedrive"])}
    work, kb = tmp_path / "work", tmp_path / "kb"
    pools: list[FakeLLMPool] = []

    def factory(cfg, work_root):
        p = FakeLLMPool(_script())
        pools.append(p)
        return p

    def run(cmd, *rest, answers=("はい",)):
        it = iter(list(answers) * 20)
        lines: list[str] = []
        rc = cli_pc.main(cmd, list(rest), str(work), llm_factory=factory, ask=lambda q: next(it),
                         out=lambda s: lines.append(str(s)), env=env, known=known,
                         gdrive_roots=[r["gdrive"]], today="2026-12-12")
        return rc, "\n".join(lines)

    return {"r": r, "work": work, "kb": kb, "run": run, "pools": pools, "tmp": tmp_path}


def _calls(pools):
    return sum(len(p.calls) for p in pools)


def _set_send(work: Path, value: bool):
    p = work / "pc-kb.yaml"
    t = p.read_text(encoding="utf-8")
    t = re.sub(r"send_to_claude: \w+", f"send_to_claude: {'true' if value else 'false'}", t)
    p.write_text(t, encoding="utf-8")


def _all_text(root: Path) -> str:
    return "".join(p.read_text(encoding="utf-8", errors="ignore") for p in root.rglob("*")
                   if p.is_file() and p.suffix in (".md", ".txt", ".jsonl", ".json", ".yaml"))


def test_full_flow_reads_only_and_writes_only_kb_and_work(world, capsys):
    r, work, kb, run, pools = world["r"], world["work"], world["kb"], world["run"], world["pools"]
    before_home = snapshot(r["base"])
    safe_fs.OPEN_LOG.clear()

    rc, out = run("pc-scan", "--kb", str(kb))
    assert rc == 0, out
    assert _calls(pools) == 0
    assert (work / "preview.md").exists() and (work / "send_list.txt").exists()

    # 同意 2: yaml が false → 0 回
    rc, out = run("pc-build")
    assert rc == 2 and _calls(pools) == 0, out
    # true でも はい が無ければ 0 回(--yes も効かない)
    _set_send(work, True)
    rc, out = run("pc-build", "--yes", answers=("y",))
    assert rc == 2 and _calls(pools) == 0, out

    rc, out = run("pc-build")
    assert rc == 0, out
    assert 0 < _calls(pools) <= 60
    for rel in ["README.md", "AGENTS.md", "CLAUDE.md", "index.md", "core/who-i-am.md", "core/work.md",
                "core/interests.md", "core/rules.md", "core/now.md", "core/writing-voice.md",
                "maps/folders.md", "maps/timeline.md", "maps/open-questions.md", "eval/REPORT.md",
                "eval/questions.jsonl", "_meta/manifest.jsonl", "_meta/scan_report.md", "_meta/run.json"]:
        assert (kb / rel).exists(), rel
    cards = list((kb / "cards").glob("*.md"))
    assert len(cards) >= 8

    capsys.readouterr()
    rc, out = run("pc-ask", "週に一度、何を見直す?")
    printed = capsys.readouterr().out
    assert rc == 0, out
    assert re.search(r"c-\d{4}", printed), printed

    rc, out = run("pc-verify")
    assert rc == 0 and "変更 0 件" in out, out

    # 読むだけ: 作りものの家は 1 バイトも変わらない
    assert snapshot(r["base"]) == before_home
    # 書いたのは KB と 作業 の中だけ
    for p in world["tmp"].rglob("*"):
        if p.is_file():
            rel = p.relative_to(world["tmp"]).parts[0]
            assert rel in ("pc", "work", "kb"), p
    # 除外の物: 開かれず・送る一覧にも・KB にも出ない
    opened = set(safe_fs.OPEN_LOG)
    send = (work / "send_list.txt").read_text(encoding="utf-8")
    kb_text = _all_text(kb)
    for name, p in {**r["secret"], **r["review"], **r["content_secret"]}.items():
        if name in r["secret"]:
            assert str(p) not in opened, name
        assert str(p) not in send and str(p).replace("\\", "/") not in send, name
        assert p.name not in kb_text, name
    # 伏せる前の文(鍵の頭)が作業フォルダにも KB にも無い
    assert "BEGIN RSA" not in _all_text(work) and "BEGIN RSA" not in kb_text


def test_max_calls_stops_and_resume_continues(world):
    work, kb, run, pools = world["work"], world["kb"], world["run"], world["pools"]
    assert run("pc-scan", "--kb", str(kb))[0] == 0
    _set_send(work, True)
    rc, out = run("pc-build", "--max-calls", "1")
    assert rc == 2 and "止まりました" in out, out
    first = _calls(pools)
    assert first == 1
    cached = (work / "cards.jsonl").read_text(encoding="utf-8").splitlines()
    assert cached, "止まる前の束は保存される"
    rc, out = run("pc-build", "--resume")
    assert rc == 0, out
    # 2 回目は、1 回目に作ったカードの束を呼び直さない
    second_card_prompts = [c["prompt"] for c in pools[-1].calls if c["role"] == "pc_card"]
    done_src = {json.loads(x)["src"] for x in cached}
    for pr in second_card_prompts:
        assert not (set(re.findall(r'tid="(t\d+)"', pr)) & done_src)


def test_send_list_edit_requires_new_hai(world):
    work, kb, run, pools = world["work"], world["kb"], world["run"], world["pools"]
    assert run("pc-scan", "--kb", str(kb))[0] == 0
    _set_send(work, True)
    assert run("pc-build")[0] == 0
    n = _calls(pools)
    lines = (work / "send_list.txt").read_text(encoding="utf-8").splitlines()
    keep = [x for x in lines if x.startswith("#")] + [x for x in lines if x and not x.startswith("#")][:-1]
    (work / "send_list.txt").write_text("\n".join(keep) + "\n", encoding="utf-8")
    rc, out = run("pc-build", answers=("いいえ",))
    assert rc == 2 and _calls(pools) == n, out


def test_repo_root_is_refused_as_work(world):
    rc = cli_pc.main("pc-scan", [], str(cli_pc.REPO_ROOT / "work_pc"), ask=lambda q: "はい",
                     out=lambda s: None, env={})
    assert rc == 2
    assert not (cli_pc.REPO_ROOT / "work_pc").exists()


def test_cli_lists_pc_commands_and_help(capsys):
    from autopilot import cli
    with pytest.raises(SystemExit) as e:
        cli.main(["--help"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    for name in cli_pc.PC_CMDS:
        assert name in out
    for name in cli_pc.PC_CMDS:
        with pytest.raises(SystemExit) as e:
            cli.main([name, "--help"])
        assert e.value.code == 0
        assert f"ap {name}" in capsys.readouterr().out
