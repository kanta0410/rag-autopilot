"""テスト用の架空の資料のフォルダを作る: PDF 3 + Markdown 2 + テキスト 1（ひまわりポンプ HP-200。実在とは無関係）。

使い方:  python tests/fixtures/make_sample_corpus.py --out data/sample_docs
"""
from __future__ import annotations

import argparse
from pathlib import Path

from make_sample_pdf import make_all, register_font, styles

MD_MANUAL = """\
# ひまわりポンプ HP-200 設置メモ

## 1. 設置場所

水平で振動のない場所に置く。吸込口は水面より下にする。

## 2. 配線

| 端子 | 用途 |
|---|---|
| L1 | 電源 |
| T1 | 温度センサ |

```
# 配線確認コマンド
hp200 check --wiring
```

端子の締付トルクは 1.2 N・m とする。
"""

MD_FAQ = """\
# HP-200 よくある質問

## Q&A

Q: 赤ランプが点滅したら?
A: 取扱説明書の F-101 を確認する。

Q: 異音がするときは?
A: 運転を止めて販売店へ連絡する。
"""

TXT_MEMO = """\
HP-200 点検メモ

1. 日常点検

毎日、ランプと音を確認する。

2. 月次点検

月に1回、フィルタを洗う。
"""


def build_extra_pdf(path: Path, font: str) -> None:
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import Paragraph, SimpleDocTemplate
    st = styles(font)
    doc = SimpleDocTemplate(str(path), pagesize=A4, title="HP-200 消耗品一覧")
    doc.build([Paragraph("HP-200 消耗品一覧", st["h1"]),
               Paragraph("1. フィルタ", st["h1"]),
               Paragraph("フィルタ PRT-11A は 6か月ごとに交換する。", st["p"])])


def make_corpus(out: str | Path) -> list:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    made = list(make_all(out))
    build_extra_pdf(out / "03_consumables.pdf", register_font())
    made.append(out / "03_consumables.pdf")
    for name, text in (("04_setup.md", MD_MANUAL), ("05_faq.md", MD_FAQ), ("06_check.txt", TXT_MEMO)):
        with open(out / name, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        made.append(out / name)
    return made


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/sample_docs")
    for p in make_corpus(ap.parse_args().out):
        print(p)
