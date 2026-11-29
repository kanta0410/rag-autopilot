"""足りたか判定（T07）: LLM に渡す証拠は本文の全文（1件 1,500字まで）。ルールで決まる場合の結果は前と同じ。"""
import json

from ragkit.sufficiency import EVIDENCE_CAP, check_sufficiency

Q = "停止の手順は？"
RICH = {"n_exact": 1, "top_cos": 0.95}  # ルールで決まらず、LLM に聞く条件


class Recorder:
    """偽の判定 LLM。渡されたプロンプトを記録する。"""

    def __init__(self, sufficient=True):
        self.prompts = []
        self.sufficient = sufficient

    def __call__(self, system, prompt):
        self.prompts.append(prompt)
        return {"ok": True, "text": json.dumps({"sufficient": self.sufficient, "missing": ""}, ensure_ascii=False)}


class NoLLM:
    def __call__(self, system, prompt):
        raise AssertionError("ルールで決まる場合は LLM を呼んではいけない")


def hit(cid, body):
    return {"chunk_id": cid, "doc_name": "D", "page_start": 1, "body": body, "body_head": body[:300]}


def test_llm_check_sees_text_beyond_300_chars(domain):
    marker = "MARK根拠文"
    body = "あ" * 420 + marker  # 根拠は 400字目より後ろ
    rec = Recorder(sufficient=True)
    r = check_sufficiency(domain, Q, [hit("h1", body)], None, RICH, rec)
    assert r["via"] == "llm"
    assert len(rec.prompts) == 1
    assert marker in rec.prompts[0]


def test_evidence_is_capped_at_1500_chars_each(domain):
    assert EVIDENCE_CAP == 1500
    body1 = "a" * 1400 + "B" * 200   # 1,600字 → 1,500字まで
    body2 = "c" * 1600                # 1,600字 → 1,500字まで（1件ごとに数える）
    rec = Recorder(sufficient=True)
    check_sufficiency(domain, Q, [hit("h1", body1), hit("h2", body2)], None, RICH, rec)
    prompt = rec.prompts[0]
    assert "a" * 1400 + "B" * 100 in prompt
    assert "B" * 101 not in prompt
    assert "c" * 1500 in prompt
    assert "c" * 1501 not in prompt


def test_rule_decisions_unchanged(domain):
    # 空
    r = check_sufficiency(domain, Q, [], None, RICH, NoLLM())
    assert r["sufficient"] is False and r["via"] == "rule" and r["reasons"] == ["no_hits"]
    # 完全一致0件でコサインが低い
    r = check_sufficiency(domain, Q, [hit("h1", "x")], None, {"n_exact": 0, "top_cos": domain.cos_threshold - 0.01}, NoLLM())
    assert r["sufficient"] is False and r["via"] == "rule" and r["reasons"] == ["low_cos"]
    # 出典なし
    draft = {"answer": "答えです。", "citations": [], "refused": False}
    r = check_sufficiency(domain, Q, [hit("h1", "本文")], draft, RICH, NoLLM())
    assert r["sufficient"] is False and r["via"] == "rule" and r["reasons"] == ["no_citations"]
    # 足りた（出典あり・要素が1つ）
    draft = {"answer": "答えです。", "citations": [{"chunk_id": "h1"}], "refused": False}
    r = check_sufficiency(domain, Q, [hit("h1", "本文")], draft, RICH, NoLLM())
    assert r["sufficient"] is True and r["via"] == "rule" and r["reasons"] == ["coverage_ok"]
