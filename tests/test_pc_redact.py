"""redact.py のテスト。値はすべて作りもの(メールは組み立て・カードは Luhn を計算)。"""
from __future__ import annotations

import pytest

from autopilot.pc.redact import content_secret, luhn_ok, mynumber_ok, redact

AT = "@"
FW = str.maketrans("0123456789-", "０１２３４５６７８９－")


def make_card(body15: str) -> str:
    for c in range(10):
        if luhn_ok(body15 + str(c)):
            return body15 + str(c)
    raise AssertionError


def make_mynum(body11: str) -> str:
    """検査数字を、テスト側で独立に計算する(公開の算式)。"""
    for c in range(10):
        d = body11 + str(c)
        p = [int(x) for x in reversed(d)]
        s = sum(p[n - 1] * (n + 1 if n <= 7 else n - 5) for n in range(2, 13))
        r = s % 11
        if p[0] == (0 if r <= 1 else 11 - r):
            return d
    raise AssertionError


def grp4(s: str, sep: str = " ") -> str:
    return sep.join(s[i:i + 4] for i in range(0, len(s), 4))


CARDS = [make_card(b) for b in ("411111111111111", "520000000000000", "340000000000000"[:15], "601100000000000", "353011133330000", "400000000000000")]
MYNUMS = [make_mynum(b) for b in ("12345678901", "98765432109", "20406080121", "11223344556", "55667788990", "31415926535")]


def _examples():
    ex = []  # (文, 入れた値(複数), 種類)
    for u, d in (("taro", "example.com"), ("hanako.sato", "mail.example.co.jp"), ("a_b+c", "test.example.org"),
                 ("info", "sample-corp.example.jp"), ("x.y.z", "example.net"), ("user123", "example.com")):
        v = u + AT + d
        ex.append((f"連絡先は{v}までお願いします。", [v], "メール"))
    ex.append(("宛先: " + "ｔ".replace("ｔ", "t") + "est" + "＠" + "example.com です", ["test" + AT + "example.com"], "メール"))
    for v in ("03-1234-5678", "090-1234-5678", "(03)1234-5678", "0312345678", "+81-3-1234-5678", "06-6123-4567", "０３－１２３４－５６７８", "080 9876 5432"):
        ex.append((f"お電話は{v}にどうぞ。営業は9時から。", [v], "電話"))
    for c in CARDS[:3]:
        ex.append((f"カード {grp4(c)} を登録", [grp4(c), c], "カード番号"))
    for c in CARDS[3:]:
        ex.append((f"番号は{grp4(c, '-')}です", [grp4(c, "-"), c], "カード番号"))
    ex.append((f"カード番号：{CARDS[0].translate(FW)}で支払い", [CARDS[0]], "カード番号"))
    for m in MYNUMS[:4]:
        ex.append((f"番号は{grp4(m)}です", [grp4(m), m], "マイナンバー"))
    ex.append((f"個人番号: 1234 5678 9012 を提出", ["1234 5678 9012"], "マイナンバー"))
    ex.append((f"マイナンバー {grp4(MYNUMS[4], '-')}（控え）", [grp4(MYNUMS[4], "-"), MYNUMS[4]], "マイナンバー"))
    ex.append((f"{grp4(MYNUMS[5]).translate(FW)}が通知された", [MYNUMS[5]], "マイナンバー"))
    for v in ("〒460-0001", "460-0001", "〒100-0005", "１００－００１４", "〒530-0001", "060-0001"):
        ex.append((f"所在地は{v}。", [v.lstrip("〒")], "郵便番号"))
    for v in ("愛知県名古屋市中区三の丸3-1-1", "東京都千代田区丸の内1-9-1", "大阪府大阪市北区梅田2丁目5番25号",
              "北海道札幌市中央区北1条西2丁目", "京都府京都市上京区烏丸通3-4", "神奈川県横浜市西区みなとみらい2-2-1"):
        if "北1条西2丁目" in v:
            v = "北海道札幌市中央区北1条西2丁目3番地"
        ex.append((f"住所は{v}です。", [v], "住所"))
    for v in ("口座番号 1234567", "普通預金 7654321", "口座：12345678", "当座 654321", "普通口座番号は1357913"):
        ex.append((f"振込先は{v}までお願いします。", [v.split()[-1][-6:] if " " in v else v[-6:]], "口座"))
    for u in ("n.tanaka", "support", "o-kawa", "dev.team"):
        v = u + AT + "example.org"
        ex.append((f"Mail: {v} 以上", [v], "メール"))
    for v in ("052-123-4567", "(052)123-4567", "070-1111-2222"):
        ex.append((f"TEL {v}", [v], "電話"))
    for v in ("愛知県名古屋市千種区不老町1番", "兵庫県神戸市中央区加納町6-5-1"):
        ex.append((f"{v}に移転しました", [v], "住所"))
    ex.append(("〒464-8601 と 464-8602", ["464-8601", "464-8602"], "郵便番号"))
    return ex


EXAMPLES = _examples()


def _hit(text, values, kind):
    out, counts = redact(text)
    gone = all(v not in out and v.translate(str.maketrans("０１２３４５６７８９－", "0123456789-")) not in out for v in values)
    return gone and counts.get(kind, 0) >= 1


def test_example_count_and_kinds():
    assert len(EXAMPLES) >= 50
    for kind in ("メール", "電話", "カード番号", "マイナンバー", "郵便番号", "住所", "口座"):
        assert sum(1 for e in EXAMPLES if e[2] == kind) >= 5, kind


def test_hit_rate_095():
    misses = [e for e in EXAMPLES if not _hit(*e)]
    rate = 1 - len(misses) / len(EXAMPLES)
    print(f"hit rate = {rate:.3f} ({len(EXAMPLES) - len(misses)}/{len(EXAMPLES)}) misses={misses}")
    assert rate >= 0.95, misses


def test_luhn_valid_cards_all_redacted():
    for c in CARDS:
        for form in (c, grp4(c), grp4(c, "-")):
            out, counts = redact(f"x {form} y")
            assert counts["カード番号"] == 1 and "[カード番号]" in out and c not in out


def test_luhn_invalid_16_digits_not_card():
    base = make_card("411111111111111")
    bad = base[:-1] + str((int(base[-1]) + 1) % 10)
    assert not luhn_ok(bad)
    out, counts = redact(f"番号 {bad} です")
    assert counts["カード番号"] == 0 and bad in out


def test_luhn_and_mynumber_helpers():
    assert luhn_ok("4111111111111111") and not luhn_ok("4111111111111112") and not luhn_ok("")
    for m in MYNUMS:
        assert mynumber_ok(m)
    assert not mynumber_ok(MYNUMS[0][:-1] + str((int(MYNUMS[0][-1]) + 1) % 10))
    assert not mynumber_ok("12345")


NOT_PII = [
    "日付は2026-12-08です", "金額は1,234,567円でした", "型番 HP-200 を購入", "会議は12:30からです",
    "バージョン 3.12.1 に更新", "締切は2026/12/31", "価格 98,000円(税込)", "製品 ABC-12345 の在庫",
    "テストは15時20分に開始", "Python 3.11.4 と 3.12.1", "ページ 123 から 145 まで", "2026年12月8日の議事録",
    "コーヒーを飲む", "ー と ― の違い",
]


def test_false_positives_at_most_one():
    bad = []
    for t in NOT_PII:
        out, counts = redact(t)
        if out != t or any(counts.values()):
            bad.append((t, out))
    assert len(NOT_PII) >= 10 and len(bad) <= 1, bad


def test_no_original_value_left_in_any_hit():
    for text, values, kind in EXAMPLES:
        if _hit(text, values, kind):
            out, _ = redact(text)
            assert all(v not in out for v in values)
            assert f"[{kind}]" in out


def test_counts_keys_and_idempotent():
    out, counts = redact("普通の文です。")
    assert out == "普通の文です。" and set(counts) == {"メール", "電話", "カード番号", "マイナンバー", "郵便番号", "住所", "口座"}
    mail = "a" + AT + "example.com"
    out1, c1 = redact(f"{mail} と 03-1234-5678")
    out2, c2 = redact(out1)
    assert out1 == out2 and sum(c2.values()) == 0 and c1["メール"] == 1 and c1["電話"] == 1


def test_content_secret_detects():
    assert content_secret("-----BEGIN OPENSSH PRIVATE KEY-----\nabc")
    assert content_secret("key = " + "sk-" + "a1B2c3D4e5F6g7H8i9J0k1")
    assert content_secret("id " + "AKIA" + "ABCDEFGHIJKLMNOP")
    assert content_secret("t " + "ghp_" + "a" * 36)
    assert content_secret("t " + "xoxb-" + "123456-abcdef")
    assert content_secret("t " + "xoxp-" + "123456-abcdef")
    assert content_secret("k " + "AIza" + "B" * 35)
    assert content_secret("パスワード: hunter2abc")
    assert content_secret("Password = abc123")
    assert content_secret("passwd:xyz")
    assert content_secret("暗証番号：1234")


def test_content_secret_none_for_plain_text():
    for t in ("今日は会議がありました。議事録を共有します。", "パスワードは定期的に変更しましょう。",
              "sk-short", "AKIAshort", "テスト用の文章 12:30 HP-200"):
        assert content_secret(t) is None, t


def test_weakness_names_are_not_redacted():
    """弱い所の明示: 人の名前・会社名は伏せない(伏せたと誤解しないこと)。"""
    text = "担当は山田太郎さん、株式会社サンプル商事の営業です。"
    out, counts = redact(text)
    assert out == text and not any(counts.values())


# ---- 監査の残り: 伏せの穴(郵便番号・電話・住所)。値はすべて作りもの
HOLES_PHONE = [
    ("番号 1 090-1234-5678 まで", "1234-5678"),
    ("2026 052-123-4567", "123-4567"),
    ("TEL 090.1234.5678", "1234.5678"),
    ("携帯 090 - 1234 - 5678", "5678"),
    ("電話 03(1234)5678", "5678"),
    ("電話 ０３（１２３４）５６７８", "5678"),
    ("携帯　090　1234　5678", "5678"),
    ("TEL +81 (0)3-1234-5678", "5678"),
    ("TEL ＋81-90-1234-5678", "5678"),
]
HOLES_POSTAL = [
    ("〒4600001", "4600001"),
    ("〒 460 0001", "0001"),
    ("郵便番号: 4600001", "4600001"),
    ("〒460 - 0001", "0001"),
]
HOLES_ADDRESS = [
    ("住所は愛知県名古屋市中区栄3丁目15-33です", "15-33"),
    ("東京都港区芝公園4丁目2番8号", "8号"),
    ("愛知県名古屋市中区栄1番地の2", "の2"),
    ("愛知県名古屋市中区栄三丁目十五番三十三号", "三十三"),
    ("名古屋市中区栄3-15-33に集合", "15-33"),
    ("横浜市西区みなとみらい2-2-1", "2-2-1"),
    ("港区芝公園4-2-8", "4-2-8"),
    ("渋谷区神南1丁目2番3号", "神南1"),
    ("愛知郡東郷町春木1番地", "春木1"),
]


@pytest.mark.parametrize("text,leak", HOLES_PHONE)
def test_hole_phone(text, leak):
    out, counts = redact(text)
    assert leak not in out and counts["電話"] == 1, out


@pytest.mark.parametrize("text,leak", HOLES_POSTAL)
def test_hole_postal(text, leak):
    out, counts = redact(text)
    assert leak not in out and counts["郵便番号"] == 1, out


@pytest.mark.parametrize("text,leak", HOLES_ADDRESS)
def test_hole_address(text, leak):
    out, counts = redact(text)
    assert leak not in out and counts["住所"] == 1, out


@pytest.mark.parametrize("text", [
    "名古屋市の予算は2025-12に決まる", "京都市では3年で2倍になった", "この地区は3-1で勝った",
    "区分1-2を参照", "管理番号 4600001 の部品", "章 0.1.2 と版 10.0.26300", "愛知県の市町村は54です",
    "点数は 3 0 - 12 でした",
])
def test_hole_fix_no_new_false_positive(text):
    out, counts = redact(text)
    assert out == text and not any(counts.values()), out
