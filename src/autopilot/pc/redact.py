"""個人情報を伏せる(設計 3.5)と、ファイルごと外す中身の検査(設計 3.4 末尾)。

文字列だけを扱う。ファイルには触らない。標準ライブラリだけ。
弱い所: 人の名前・会社名・生年月日・都道府県の無い住所は伏せられない。
"""
from __future__ import annotations

import re

KINDS = ("メール", "電話", "カード番号", "マイナンバー", "郵便番号", "住所", "口座")

_FW_DIGITS = str.maketrans("０１２３４５６７８９＠（）", "0123456789@()")
_HYPHENS_BETWEEN_DIGITS = re.compile(r"(?<=\d)[-－ー―−‐‑–](?=\d)")


def _normalize(text: str) -> str:
    """全角の数字・かっこ・@ を半角に。数字に挟まれたハイフン類は半角 - に(「コーヒー」の ー は守る)。"""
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
    r"(?<!\d)(?<!\d[ -])(?:\+81[- ]?\(?\d{1,4}\)?[- ]?\d{1,4}[- ]?\d{3,4}"
    r"|\(?0\d{1,4}\)?[- ]?\d{1,4}[- ]?\d{3,4})(?!\d)"
)
_POSTAL = re.compile(r"(?<!\d)〒?\s?\d{3}-\d{4}(?!\d)")
_ADDRESS = re.compile(
    r"(?:北海道|東京都|(?:京都|大阪)府|[一-龥]{2,3}県)[^\n]{1,20}?[市区町村郡][^\n]{0,30}?\d+(?:-\d+|丁目|番地?|号)+"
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
            ok = 10 <= len(d) <= 13  # 81 + 先頭 0 を除いた 9〜10 桁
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
