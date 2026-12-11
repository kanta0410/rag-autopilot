"""個人情報を伏せる(設計 3.5)と、ファイルごと外す中身の検査(設計 3.4 末尾)。

文字列だけを扱う。ファイルには触らない。標準ライブラリだけ。
弱い所: 人の名前・会社名・生年月日は伏せられない。都道府県の無い住所は「市+区」「郡+町村」「東京 23 区」の形だけ伏せる。
"""
from __future__ import annotations

import re

KINDS = ("メール", "電話", "カード番号", "マイナンバー", "郵便番号", "住所", "口座")

_FW_DIGITS = str.maketrans("０１２３４５６７８９＠（）＋．\u3000", "0123456789@()+. ")
_HYPHENS_BETWEEN_DIGITS = re.compile(r"(?<=\d)[-－ー―−‐‑–](?=\d)")


def _normalize(text: str) -> str:
    """全角の数字・かっこ・@・+・.・空白を半角に。数字に挟まれたハイフン類は半角 - に(「コーヒー」の ー は守る)。"""
    text = text.translate(_FW_DIGITS)
    return _HYPHENS_BETWEEN_DIGITS.sub("-", text)


def luhn_ok(digits: str) -> bool:
    if not digits or not digits.isdigit() or not digits.isascii():
        return False
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def mynumber_ok(digits12: str) -> bool:
    """マイナンバーの検査数字(公開の算式)。最下位を P1(検査数字)、上へ P2..P12。
    Qn = n+1 (n=1..6)、n-5 (n=7..12)。合計 mod 11 が 0・1 なら 0、他は 11-余り。"""
    if len(digits12) != 12 or not digits12.isdigit() or not digits12.isascii():
        return False
    p = [int(c) for c in reversed(digits12)]  # p[0]=P1
    total = 0
    for n in range(2, 13):
        q = n + 1 if n <= 7 else n - 5
        total += p[n - 1] * q
    r = total % 11
    check = 0 if r <= 1 else 11 - r
    return p[0] == check


_CARD = re.compile(r"(?<!\d)\d(?:[ -]?\d){12,15}(?!\d)")
_MYNUM = re.compile(r"(?<!\d)\d{4}[ -]?\d{4}[ -]?\d{4}(?!\d)")
_PHONE = re.compile(
    # 国際の形。「+81 (0)3-…」の (0) も含める
    r"(?<!\d)\+81[- ]?(?:\(0\)[- ]?)?\(?\d{1,4}\)?[- ]?\d{1,4}[- ]?\d{3,4}(?!\d)"
    # 区切りがはっきりした形。前に別の数字があっても電話とみなす(「1 090-…」)
    r"|(?<!\d)(?<!\d-)(?:0[5789]0(?P<m> ?- ?| |\.)\d{4}(?P=m)\d{4}"
    r"|0\d{1,4} ?- ?\d{1,4} ?- ?\d{4}"
    r"|0\d{1,4}\.\d{1,4}\.\d{4}"
    r"|\(?0\d{1,4} ?\( ?\d{1,4} ?\) ?\d{4}"
    r"|\(0\d{1,4}\) ?\d{1,4}[- ]?\d{4})(?!\d)"
    # 区切りがゆるい形。長い数字の並びの途中は拾わない
    r"|(?<!\d)(?<!\d[ -])\(?0\d{1,4}\)?[- ]?\d{1,4}[- ]?\d{3,4}(?!\d)"
)
_POSTAL = re.compile(
    r"〒 ?\d{3}(?: ?- ?| )?\d{4}(?!\d)"
    r"|(?<=郵便番号)[ :：]{0,3}\d{3}(?: ?- ?| )?\d{4}(?!\d)"
    r"|(?<!\d)\d{3}-\d{4}(?!\d)"
)

# 住所の番地。漢数字は「丁目・番・号」の前だけ数とみなす。番地は後ろの「15-33」「の2」まで全部伏せる
_NUM = r"(?:\d+|[一二三四五六七八九十百]+(?=丁目|番|号))"
_BANCHI = rf"{_NUM}(?:丁目|番地|番|号|-(?=\d))(?:丁目|番地|番|号|-|の(?=\d)|{_NUM})*"
# 都道府県が無いときは「丁目・番地」か「1-2」の形だけ(西暦の 2025-12 は拾わない)
_BANCHI_STRICT = rf"(?<![\d-])(?=\d{{1,3}}-\d|{_NUM}(?:丁目|番地)){_BANCHI}"
_TOKYO_WARDS = ("千代田|中央|港|新宿|文京|台東|墨田|江東|品川|目黒|大田|世田谷|渋谷|中野|杉並|豊島|北|荒川|板橋|練馬|"
                "足立|葛飾|江戸川")
_TOWN = r"[^\s\d、。,:：はをで]"
_ADDRESS = re.compile(
    rf"(?:北海道|東京都|(?:京都|大阪)府|[一-龥]{{2,3}}県)[^\n]{{1,20}}?[市区町村郡][^\n]{{0,30}}?{_BANCHI}"
    # 政令市の「○○市○○区」・郡の「○○郡○○町」・東京 23 区は、都道府県が無くても伏せる
    rf"|(?:[一-龥]{{1,5}}市[一-龥]{{1,4}}区|[一-龥]{{1,5}}郡[一-龥]{{1,5}}[町村]|(?:{_TOKYO_WARDS})区)"
    rf"{_TOWN}{{1,15}}?{_BANCHI_STRICT}"
)
_ACCOUNT = re.compile(r"(?:口座|普通|当座)\D{0,6}\d{6,8}(?!\d)")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
_MYNUM_CONTEXT = ("個人番号", "マイナンバー")


def _digits(s: str) -> str:
    return re.sub(r"\D", "", s)


def redact(text: str) -> tuple[str, dict[str, int]]:
    """伏せた文と、種類ごとの数を返す。"""
    counts = {k: 0 for k in KINDS}
    text = _normalize(text)

    def card(m: re.Match) -> str:
        if luhn_ok(_digits(m.group(0))):
            counts["カード番号"] += 1
            return "[カード番号]"
        return m.group(0)

    text = _CARD.sub(card, text)

    def mynum(m: re.Match) -> str:
        near = text[max(0, m.start() - 20):m.end() + 20]
        if mynumber_ok(_digits(m.group(0))) or any(w in near for w in _MYNUM_CONTEXT):
            counts["マイナンバー"] += 1
            return "[マイナンバー]"
        return m.group(0)

    text = _MYNUM.sub(mynum, text)

    def phone(m: re.Match) -> str:
        d = _digits(m.group(0))
        if m.group(0).startswith("+"):
            ok = 10 <= len(d) <= 13  # 81 + 先頭 0 を除いた 9〜10 桁(「(0)」があれば 1 桁増える)
        else:
            ok = 10 <= len(d) <= 11
        if not ok:
            return m.group(0)
        counts["電話"] += 1
        return "[電話]"

    text = _PHONE.sub(phone, text)

    for kind, rx in (("郵便番号", _POSTAL), ("住所", _ADDRESS), ("口座", _ACCOUNT), ("メール", _EMAIL)):
        text, n = rx.subn(f"[{kind}]", text)
        counts[kind] += n
    return text, counts


_SECRET_RULES = (
    ("秘密鍵", re.compile(r"-----BEGIN")),
    ("APIキー(sk-)", re.compile(r"sk-[A-Za-z0-9_-]{20,}")),
    ("APIキー(AWS)", re.compile(r"AKIA[A-Z0-9]{16}")),
    ("APIキー(GitHub)", re.compile(r"ghp_[A-Za-z0-9]{36}")),
    ("APIキー(Slack)", re.compile(r"xox[bp]-[A-Za-z0-9-]{5,}")),
    ("APIキー(Google)", re.compile(r"AIza[0-9A-Za-z_-]{35}")),
    ("パスワード", re.compile(r"(?:パスワード|password|passwd|暗証番号)\s*[:：=]\s*\S+", re.IGNORECASE)),
)


def content_secret(text: str) -> str | None:
    """ファイルごと外す理由(種類の名前)。無ければ None。"""
    for name, rx in _SECRET_RULES:
        if rx.search(text):
            return name
    return None
