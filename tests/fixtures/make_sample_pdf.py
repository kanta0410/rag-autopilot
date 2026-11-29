"""テスト用の架空 PDF を作る（reportlab: BSD）。実在の会社・製品・資料とは関係ない。

作るもの（--out のフォルダに2つ）:
  01_pump_guide.pdf     「ひまわりポンプ HP-200 保守ガイド」（章・節・表・長い節・コード F-101/F-205・部品 PRT-11A）
  02_notices.pdf        「HP-200 お知らせ・導入台帳」（通知 NT-2026-001 の本文・台帳。NT-2026-002 は台帳に名前だけ）

使い方:  python tests/fixtures/make_sample_pdf.py --out data/sample_pdf
日本語はシステムの日本語フォントがあれば使い、無ければ reportlab 内蔵の CID フォント（HeiseiKakuGo-W5）を使う。
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msgothic.ttc", r"C:\Windows\Fonts\meiryo.ttc", r"C:\Windows\Fonts\BIZ-UDGothicR.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/Hiragino Sans GB.ttc",
]


def register_font() -> str:
    if os.environ.get("RAGKIT_SAMPLE_FONT") != "cid":
        for p in FONT_CANDIDATES:
            if os.path.exists(p):
                try:
                    pdfmetrics.registerFont(TTFont("JP", p, subfontIndex=0))
                    return "JP"
                except Exception:  # noqa: BLE001
                    continue
    pdfmetrics.registerFont(UnicodeCIDFont("HeiseiKakuGo-W5"))
    return "HeiseiKakuGo-W5"


def styles(font: str):
    return {
        "h1": ParagraphStyle("h1", fontName=font, fontSize=16, leading=22, spaceBefore=10, spaceAfter=6),
        "h2": ParagraphStyle("h2", fontName=font, fontSize=13, leading=18, spaceBefore=8, spaceAfter=4),
        "p": ParagraphStyle("p", fontName=font, fontSize=10, leading=15, spaceAfter=4),
        "t": ParagraphStyle("t", fontName=font, fontSize=9, leading=12),
    }


def table(rows, st, widths=None):
    data = [[Paragraph(c, st["t"]) for c in r] for r in rows]
    t = Table(data, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.6, colors.black), ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                           ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return t


def footer_factory(font: str):
    def _footer(canvas, doc):
        canvas.setFont(font, 8)
        canvas.drawCentredString(A4[0] / 2, 22, f"- {doc.page} -")
    return _footer


LONG = ("フィルターカートリッジを交換するときは、まず電源を切り、吸込み側のバルブを閉じます。"
        "次に、ケースのボルト6本を対角の順にゆるめ、カバーを外します。古いカートリッジを真上に引き抜き、パッキンの溝にごみが残っていないかを目で確かめます。"
        "新しいカートリッジを入れるときは、PRT-11A の向きの刻印を上にそろえます。")


def build_guide(path: Path, font: str):
    st = styles(font)
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=50, rightMargin=50, topMargin=60, bottomMargin=60,
                            title="ひまわりポンプ HP-200 保守ガイド")
    s = []
    s += [Paragraph("ひまわりポンプ HP-200 保守ガイド", st["h1"]), Paragraph("DOC-HP-001 Rev.1.0", st["p"])]
    s += [Paragraph("1. 概要", st["h1"]), Paragraph("1.1 機種と構成", st["h2"]),
          Paragraph("HP-200 は工場の冷却水を送る小型ポンプです。主要部品はモーター、フィルターカートリッジ PRT-11A、圧力センサーです。", st["p"]),
          Paragraph("1.2 現場での呼び方", st["h2"]),
          Paragraph("現場では次の呼び方が使われます。呼び方が違っても、コードで確認してください。", st["p"]),
          table([["コード", "現場での呼称", "意味"], ["F-101", "赤ランプ", "吸込み圧低下"], ["F-205", "黄ランプ", "モーター過熱"]], st, [80, 120, 200])]
    s += [PageBreak(), Paragraph("2. 異常表示", st["h1"]), Paragraph("2.1 F-101 吸込み圧低下", st["h2"]),
          Paragraph("F-101 は吸込み圧が 0.05MPa を下回ると出ます。まず吸込み側のバルブが開いているかを確認します。開いていれば、フィルターが詰まっています。", st["p"]),
          Paragraph("2.2 F-205 モーター過熱", st["h2"]),
          Paragraph("F-205 はモーター温度が 85度を超えると出ます。運転を止め、30分冷ましてから再起動します。3回続けて出たら使用を止め、保守窓口へ連絡します。", st["p"])]
    s += [PageBreak(), Paragraph("3. 交換手順", st["h1"]), Paragraph("3.1 フィルター交換", st["h2"])]
    for i in range(6):   # 800字を超えるように段落を並べる（段落の境目で分割される）
        s.append(Paragraph(f"（手順{i + 1}）" + LONG, st["p"]))
    s += [Paragraph("3.2 締め付けトルク", st["h2"]),
          table([["箇所", "トルク", "回数"], ["ケースのボルト", "6.5 N·m", "6本"], ["バルブのナット", "4.0 N·m", "2個"]], st, [150, 100, 100])]
    f = footer_factory(font)
    doc.build(s, onFirstPage=f, onLaterPages=f)


def build_notices(path: Path, font: str):
    st = styles(font)
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=50, rightMargin=50, topMargin=60, bottomMargin=60,
                            title="HP-200 お知らせ・導入台帳")
    s = [Paragraph("HP-200 お知らせ・導入台帳", st["h1"]), Paragraph("DOC-HP-002 Rev.1.0", st["p"])]
    s += [Paragraph("1. お知らせ", st["h1"]), Paragraph("1.1 NT-2026-001 F-205 誤表示の対策", st["h2"]),
          table([["項目", "内容"], ["機種", "HP-200"], ["製造ロット", "L2401〜L2405"], ["FW", "2.0.0〜2.3.9"]], st, [100, 250]),
          Paragraph("対象の機体は、制御ソフトを 2.4.0 へ更新します。更新するまで F-205 が誤って出ることがあります。", st["p"])]
    s += [PageBreak(), Paragraph("2. 導入台帳", st["h1"]), Paragraph("2.1 導入機器", st["h2"]),
          table([["機体ID", "機種", "ロット", "FW"], ["U-001", "HP-200", "L2403", "2.1.0"], ["U-002", "HP-200", "L2410", "2.4.0"],
                 ["U-003", "HP-100", "L2403", "1.9.0"]], st, [80, 100, 100, 80]),
          Paragraph("2.2 更新予定", st["h2"]),
          Paragraph("U-001 は NT-2026-002 の更新を 2026-12-20 までに行う予定です。", st["p"])]
    f = footer_factory(font)
    doc.build(s, onFirstPage=f, onLaterPages=f)


def make_all(out: str | Path) -> list:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    font = register_font()
    build_guide(out / "01_pump_guide.pdf", font)
    build_notices(out / "02_notices.pdf", font)
    return [out / "01_pump_guide.pdf", out / "02_notices.pdf"]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/sample_pdf")
    a = ap.parse_args()
    for p in make_all(a.out):
        print(p)
