"""テスト共通。LLM は偽物（API も claude も呼ばない）。埋め込みは hash（モデルを落とさない）。"""
import json
import os
import re
import sys
from pathlib import Path

import pytest

os.environ["RAGKIT_EMBEDDER"] = "hash"
ROOT = Path(__file__).resolve().parents[1]
# 手元の domain/domain.yaml（自分の資料用）にテストが左右されないよう、例の設定に固定する
os.environ["RAGKIT_DOMAIN"] = str(ROOT / "domain" / "example.yaml")
for p in (ROOT / "src", ROOT / "eval", ROOT / "tests" / "fixtures"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from ragkit.domain import load_domain  # noqa: E402
from ragkit.store import connect, ingest  # noqa: E402


class FakeLLM:
    """偽の LLM。呼ばれた回数と中身を記録する。

    answer_mode: "cite_first"=先頭の資料を引用して答える / "refuse"=断る / "bad_json"=壊れた返答 / "bad_cite"=渡していない出典
    sufficient: 足りたか判定への返事 / agent_script: エージェントの各手（dict のリスト。尽きたら同じ検索を繰り返す）
    """

    def __init__(self, answer_mode="cite_first", sufficient=True, agent_script=None, agent_forever=False):
        self.answer_mode, self.sufficient = answer_mode, sufficient
        self.agent_script, self.agent_forever = list(agent_script or []), agent_forever
        self.calls = []

    def __call__(self, system, prompt):
        if "調査エージェント" in system:
            kind = "agent"
        elif "証拠チェッカー" in system:
            kind = "sufficiency"
        else:
            kind = "answer"
        self.calls.append(kind)
        if kind == "agent":
            if self.agent_script:
                step = self.agent_script.pop(0)
            elif self.agent_forever:
                step = {"tool": "search", "args": {"query": "別の言い方", "k": 3}}
            else:
                step = {"done": True}
            return {"ok": True, "text": json.dumps(step, ensure_ascii=False)}
        if kind == "sufficiency":
            return {"ok": True, "text": json.dumps({"sufficient": self.sufficient, "missing": "もう少し"})}
        return {"ok": True, "text": self._answer(prompt)}

    def _answer(self, prompt):
        if self.answer_mode == "bad_json":
            return "これは JSON ではありません"
        if self.answer_mode == "refuse":
            return json.dumps({"answer": "資料からは判断できません。", "citations": [], "refused": True}, ensure_ascii=False)
        m = re.search(r"【資料1】chunk_id: (\S+) ／ 文書: (.+?)(?: ／ 文書番号:[^／]*)? ／ p\.(\d+)", prompt)
        if not m:
            return json.dumps({"answer": "資料からは判断できません。", "citations": [], "refused": True}, ensure_ascii=False)
        cid, doc, page = m.group(1), m.group(2), int(m.group(3))
        if self.answer_mode == "bad_cite":
            cid, doc = "nonexistent-p9-999", "存在しない文書"
        return json.dumps({"answer": f"答えです【{doc} p.{page}】", "citations": [{"doc": doc, "page": page, "chunk_id": cid}],
                           "refused": False}, ensure_ascii=False)


@pytest.fixture(scope="session")
def domain():
    return load_domain(ROOT / "domain" / "example.yaml")


@pytest.fixture(scope="session")
def sample_pdf_dir(tmp_path_factory):
    pytest.importorskip("reportlab")
    from make_sample_pdf import make_all
    d = tmp_path_factory.mktemp("pdf")
    make_all(d)
    return d


@pytest.fixture(scope="session")
def db_path(tmp_path_factory, sample_pdf_dir, domain):
    out = str(tmp_path_factory.mktemp("db") / "rag.db")
    ingest(str(sample_pdf_dir), domain, out)
    return out


@pytest.fixture()
def db(db_path):
    c = connect(db_path)
    yield c
    c.close()


@pytest.fixture()
def fake_llm():
    return FakeLLM
