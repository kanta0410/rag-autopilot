"""通し(設計 6章 test_pc_e2e・作業表 P13)。偽の LLM で scan → build → ask → verify。本物の PC は使わない。

確かめること:
- 作りものの家の全ファイルの ハッシュ・大きさ・更新日時・件数が、通しの前後で 1つも変わらない(読むだけ)
- 書いたのは KB と 作業 の中だけ(tmp の親を丸ごと比べる)
- 除外の物(.ssh・.env・鍵・パスワード・ブラウザ・メール・AppData・ほかの利用者)は、開かれず・送る一覧にも・カードにも出ない
- 同意: yaml が false なら LLM 0 回。true でも はい が無ければ 0 回
- --max-calls で止まり、--resume で続き(作ったカードは作り直さない)
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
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


# ---- 監査 P15 の指摘を再現するテスト(直した後は通る)
def test_existing_folders_are_refused_as_work_or_kb(world, tmp_path):
    busy = tmp_path / "busy"
    busy.mkdir()
    (busy / "大事.txt").write_text("消さないで", encoding="utf-8")
    for args, root in ((["--kb", str(world["kb"])], busy), (["--kb", str(busy)], world["work"])):
        rc = cli_pc.main("pc-scan", args, str(root), ask=lambda q: "はい", out=lambda s: None,
                         env={"USERPROFILE": str(world["r"]["home"])}, known={}, gdrive_roots=[])
        assert rc == 2
    assert (busy / "大事.txt").read_text(encoding="utf-8") == "消さないで"
    assert sorted(p.name for p in busy.iterdir()) == ["大事.txt"]
    # ホーム・ドキュメントそのものも断る
    rc = cli_pc.main("pc-scan", [], str(world["r"]["documents"]), ask=lambda q: "はい", out=lambda s: None,
                     env={"USERPROFILE": str(world["r"]["home"])}, known={"Documents": world["r"]["documents"]})
    assert rc == 2


def test_pc_yaml_cannot_change_child_env_rules():
    cfg = cli_pc.llm_config({"llm": {"drop_env_names": [], "drop_env_suffixes": []}, "models": {"pc_card": "haiku"}})
    assert "_API_KEY" in cfg["llm"]["drop_env_suffixes"] and "ANTHROPIC_BASE_URL" in cfg["llm"]["drop_env_names"]
    assert cfg["models"]["pc_card"] == "haiku"


def test_consent_binds_to_content_not_only_paths(world):
    from autopilot.pc import consent
    work, kb, run = world["work"], world["kb"], world["run"]
    assert run("pc-scan", "--kb", str(kb))[0] == 0
    _set_send(work, True)
    from autopilot.pc.sink import Sink
    s = Sink(work)
    assert consent.grant_consent2(s, work, {"send_to_claude": True}, lambda q: "はい")
    idx = (work / "texts.jsonl").read_text(encoding="utf-8")
    (work / "texts.jsonl").write_text(idx.replace('"chars": ', '"chars": 1', 1), encoding="utf-8")
    assert not consent.consent2_valid(s, work, {"send_to_claude": True})


def test_add_refuses_excluded_places(world):
    r = world["r"]
    lines = []
    rc = cli_pc.main("pc-scan", ["--kb", str(world["kb"]), "--add", str(r["home"] / ".ssh")], str(world["work"]),
                     ask=lambda q: "いいえ", out=lines.append, env={"USERPROFILE": str(r["home"])},
                     known={"Documents": r["documents"]}, gdrive_roots=[])
    assert rc == 1
    assert any("断った" in x and ".ssh" in x for x in lines), lines


def test_card_prompt_sends_only_redacted_file_name():
    from autopilot.pc import cards
    tel = "090-1234-5678"
    llm = FakeLLMPool({"pc_card": lambda s, p: {"cards": []}})
    cards.make_cards(llm, [{"tid": "t001", "path": "D:/秘密の場所/" + tel + "_見積.md", "kind": "md",
                            "mtime": "2026-01-01", "text": "本文" * 30, "by_me_hint": "unknown"}])
    prompt = llm.calls[0]["prompt"]
    assert tel not in prompt and "秘密の場所" not in prompt and "_見積.md" in prompt


# ---- 監査の残り: G: のストリーミング(クラウドだけの印が立たない)は、既定で目録だけ
def test_streaming_root_is_detected_by_drive_letter():
    from autopilot.pc.known_folders import is_streaming_root
    if os.name != "nt":
        pytest.skip("Windows のドライブ文字の形")
    assert is_streaming_root(Path("G:\\マイドライブ"))
    assert is_streaming_root(Path("H:\\My Drive"))
    assert not is_streaming_root(Path("C:\\work\\Google Drive\\My Drive"))   # ミラー(手元にある)
    assert not is_streaming_root(Path("G:\\仕事"))


def _send_list(work):
    return (work / "send_list.txt").read_text(encoding="utf-8")


def test_streaming_drive_is_catalogued_but_never_opened(world, monkeypatch):
    from autopilot.pc import known_folders
    gd = world["r"]["gdrive"]
    monkeypatch.setattr(known_folders, "is_streaming_root", lambda p: Path(p) == gd)
    safe_fs.OPEN_LOG.clear()
    rc, out = world["run"]("pc-scan")
    assert rc == 0, out
    assert not [p for p in safe_fs.OPEN_LOG if str(gd) in p]
    assert str(gd) not in _send_list(world["work"])
    with contextlib.closing(sqlite3.connect(str(world["work"] / "catalog.db"))) as con:
        rows = con.execute("SELECT cloud_only FROM files WHERE name = ?", ("読書 メモ.md",)).fetchall()
    assert rows == [(1,)]          # 目録には入る
    assert "目録だけ" in out


def test_streaming_folder_added_by_person_is_read(world, monkeypatch):
    from autopilot.pc import known_folders, rules
    from make_pc_home import BODY, write_text
    real = rules.dir_excluded     # テストの一時フォルダは AppData の下なので、--add が断られないようにする
    monkeypatch.setattr(rules, "dir_excluded", lambda n: None if n == "AppData" else real(n))
    gd = world["r"]["gdrive"]
    picked = write_text(gd / "仕事" / "選んだ メモ.md", "# 選んだ\n\n" + BODY + "\n選んだフォルダの文。")
    monkeypatch.setattr(known_folders, "is_streaming_root", lambda p: Path(p) == gd)
    safe_fs.OPEN_LOG.clear()
    rc, out = world["run"]("pc-scan", "--add", str(gd / "仕事"))
    assert rc == 0, out
    assert str(picked) in _send_list(world["work"])
    assert not [p for p in safe_fs.OPEN_LOG if "読書 メモ.md" in p]   # 選んでいない物は開かない
