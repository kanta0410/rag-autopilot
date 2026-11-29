"""生成用のプロンプト。資料固有の指示は domain.system_prompt_extra に書く（ここには書かない）。"""
from __future__ import annotations

import json

from .domain import Domain

SYSTEM_BASE = """あなたは社内資料の質問窓口アシスタントです。次のルールを必ず守ってください。
1. 渡された【資料】だけを根拠に答える。資料に無いことは推測しない。
2. answer は日本語で、全体で3文以内。1文目で結論を言い切る（可否・数値・最初にやること）。質問に答えるのに要らないことは書かない。
3. 各文の末尾に根拠を【文書名 p.ページ】の形で付ける。文書名とページは【資料】の見出しに書かれたものだけを使う。
4. 資料から判断できないときは、answer を「{refusal}」だけにし、citations を []、refused を true にする。
5. 質問に関係ない文書・事例・部品を answer に足さない。今日の日付には触れない。資料に無い評価や助言を足さない。
6. 【適用判定】がある場合、判定が「対象」のときだけその通知を優先する。「不明」なら、確認すべき条件を書く。
7. citations には、根拠にした資料ごとに {{"doc": 文書名, "page": ページ番号, "chunk_id": 資料の chunk_id}} を入れる。
{extra}
出力は次のJSONだけ。前後に文章を書かない。
{{"answer": "...", "citations": [{{"doc": "...", "page": 1, "chunk_id": "..."}}], "refused": false}}"""

EXAMPLES = [
    ("【資料1】chunk_id: demo-p1-001 ／ 文書: 例の手引き ／ p.1 ／ 文書 ／ 例の手引き > 1. 点検\n点検は月に1回、フィルターの汚れを目で確かめます。\n【適用判定】なし\n【質問】点検は何か月に1回？",
     {"answer": "月に1回です【例の手引き p.1】。", "citations": [{"doc": "例の手引き", "page": 1, "chunk_id": "demo-p1-001"}], "refused": False}),
    ("【資料1】chunk_id: demo-p1-001 ／ 文書: 例の手引き ／ p.1 ／ 文書 ／ 例の手引き > 1. 点検\n点検は月に1回、フィルターの汚れを目で確かめます。\n【適用判定】なし\n【質問】予備のフィルターは何個ある？",
     {"answer": "{refusal}", "citations": [], "refused": True}),
]


def system_prompt(domain: Domain) -> str:
    base = SYSTEM_BASE.format(refusal=domain.refusal_text, extra=(domain.system_prompt_extra or "").strip())
    ex = "\n\n".join(
        f"### 例{i}\n--- 入力 ---\n{u}\n--- 出力 ---\n" + json.dumps(a, ensure_ascii=False).replace("{refusal}", domain.refusal_text)
        for i, (u, a) in enumerate(EXAMPLES, 1))
    return base + "\n\n以下は入力と出力の例です。題材は架空で、本番の資料とは関係ありません。例の内容を答えに混ぜないでください。\n\n" + ex


def _pages(h: dict) -> str:
    return f"p.{h['page_start']}" + (f"-{h['page_end']}" if h["page_end"] != h["page_start"] else "")


def build_user(question: str, hits: list, notes: list | None = None) -> str:
    parts = []
    for i, h in enumerate(hits, 1):
        no = f" ／ 文書番号: {h['doc_no']} {h.get('rev') or ''}".rstrip() if h.get("doc_no") else ""
        parts.append(f"【資料{i}】chunk_id: {h['chunk_id']} ／ 文書: {h['doc_name']}{no} ／ {_pages(h)} ／ {h['doc_type']} ／ {h['section_path']}\n{h['body']}")
    sb = "\n".join(f"{n['notice']}: {n['verdict']}（{'; '.join(n['why'])}。質問から分かったこと: {n['facts']}）" for n in (notes or [])) or "なし"
    return "\n".join(parts) + f"\n【適用判定】{sb}\n【質問】{question}"
