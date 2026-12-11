"""同意は 2 回(設計 3.6)。親が先に書いた合格のテスト。子は変えない。

契約(autopilot.pc.consent):
- consent1(ask) -> bool                     ask("問い") の答えが「はい」のときだけ True(y・yes・空・はーい は False)
- read_send_list(sink, work_root) -> list[str]     send_list.txt の行(空行と # で始まる行は外す)
- send_list_hash(sink, work_root) -> str
- grant_consent2(sink, work_root, pc_cfg: dict, ask, yes: bool = False) -> bool
      pc_cfg["send_to_claude"] が True で、ask の答えが「はい」のときだけ True。consent2.json に一覧のハッシュを残す。
      yes(--yes)は効かない。
- consent2_valid(sink, work_root, pc_cfg) -> bool   send_to_claude が True・consent2.json があり・今の一覧のハッシュと同じ
"""
from __future__ import annotations

import pytest

from autopilot.llm_pool import FakeLLMPool
from autopilot.pc import consent
from autopilot.pc.sink import Sink


@pytest.fixture()
def env(tmp_path):
    work = tmp_path / "work"
    s = Sink(work, tmp_path / "kb")
    s.write_text(work / "send_list.txt", "# 送るファイル\nC:/x/a.md\nC:/x/b.docx\n\n")
    return s, work


def _ask(answer):
    asked = []

    def f(q):
        asked.append(q)
        return answer
    f.asked = asked
    return f


@pytest.mark.parametrize("ans,ok", [("はい", True), (" はい ", True), ("y", False), ("yes", False), ("", False),
                                    ("いいえ", False), ("はーい", False)])
def test_consent1_only_hai(ans, ok):
    assert consent.consent1(_ask(ans)) is ok


def test_send_list_reads_lines(env):
    s, work = env
    assert consent.read_send_list(s, work) == ["C:/x/a.md", "C:/x/b.docx"]


def test_false_in_yaml_means_no_llm_even_with_hai(env):
    s, work = env
    llm = FakeLLMPool({})
    ask = _ask("はい")
    assert consent.grant_consent2(s, work, {"send_to_claude": False}, ask) is False
    assert consent.consent2_valid(s, work, {"send_to_claude": False}) is False
    assert llm.calls == []


def test_true_without_hai_is_refused(env):
    s, work = env
    assert consent.grant_consent2(s, work, {"send_to_claude": True}, _ask("y")) is False
    assert consent.consent2_valid(s, work, {"send_to_claude": True}) is False


def test_yes_flag_does_not_skip(env):
    s, work = env
    ask = _ask("")
    assert consent.grant_consent2(s, work, {"send_to_claude": True}, ask, yes=True) is False
    assert ask.asked, "--yes でも問いは出る"


def test_true_and_hai_grants_and_binds_to_list(env):
    s, work = env
    cfg = {"send_to_claude": True}
    assert consent.grant_consent2(s, work, cfg, _ask("はい")) is True
    assert consent.consent2_valid(s, work, cfg) is True
    # 一覧が変われば聞き直す
    s.write_text(work / "send_list.txt", "C:/x/a.md\n")
    assert consent.consent2_valid(s, work, cfg) is False
    # yaml を false に戻しても無効
    s.write_text(work / "send_list.txt", "# 送るファイル\nC:/x/a.md\nC:/x/b.docx\n\n")
    assert consent.consent2_valid(s, work, cfg) is True
    assert consent.consent2_valid(s, work, {"send_to_claude": False}) is False


def test_hash_ignores_comments_and_blank_lines(env):
    s, work = env
    h1 = consent.send_list_hash(s, work)
    s.write_text(work / "send_list.txt", "C:/x/a.md\n# メモ\nC:/x/b.docx\n")
    assert consent.send_list_hash(s, work) == h1
