"""送る前の下見(設計 3.6)。preview.md と send_list.txt を作業フォルダに書く。

scan の形:
  {"scope": [(ラベル, パス)], "top_folders": [(フォルダ, 件数)], "by_ext": {拡張子: 件数},
   "send": [{"path", "chars"}], "excluded": {理由: 数}, "review_names": [名前],
   "redactions": {種類: 数}, "samples": [文], "profile_limits": {"quick": 150, "full": 1200}}
見積もりは全部〔推定〕。
"""
from __future__ import annotations

import math

SEND_LIST_HEADER = (
    "# 送るファイルの一覧。この行を消すと、そのファイルは Claude に送りません。\n"
    "# 行を消したら保存して、もう一度 はい を打ってください(一覧が変わると同意は聞き直します)。\n"
)
EXCLUDE_KEYS = ["除外", "要確認", "クラウドだけ", "読めない", "短すぎ", "重複"]
PER_FILE_CHARS = {"quick": 4000, "full": 6000}
CARD_FILES_PER_CALL = 10
CARD_CHARS_PER_CALL = 30000
P7_CALLS = {"quick": 8, "full": 24}
P9_CALLS = {"quick": 12, "full": 34}
SEC_PER_CALL = 60
CONCURRENCY = 3
OVERHEAD_MIN = {"quick": 11, "full": 17}
WEAK = ("弱い所: 人の名前・会社名・生年月日は伏せられません。都道府県の無い住所は、残ることがあります。"
        "伏せの当たり率は〔未測定〕です。気になるファイルは send_list.txt から行を消してください。")


def estimate_calls(n_files: int, chars_total: int, profile: str) -> dict:
    """P6 は ceil(件数/10) と ceil(字数/3万) の大きい方 + P7 + P9。1 回 約 60 秒・同時 3 本〔推定〕。"""
    p6 = max(math.ceil(n_files / CARD_FILES_PER_CALL), math.ceil(chars_total / CARD_CHARS_PER_CALL)) if n_files > 0 else 0
    calls = p6 + P7_CALLS[profile] + P9_CALLS[profile]
    minutes = math.ceil(calls * SEC_PER_CALL / CONCURRENCY / 60) + OVERHEAD_MIN[profile]
    return {"calls": calls, "minutes": minutes}


def _est_for(send: list[dict], profile: str, limit: int) -> tuple[int, int, dict]:
    use = send[:limit]
    cap = PER_FILE_CHARS[profile]
    chars = sum(min(int(x.get("chars", 0)), cap) for x in use)
    return len(use), chars, estimate_calls(len(use), chars, profile)


def build_preview(sink, work_root, scan: dict) -> str:
    send = list(scan.get("send", []))
    limits = scan.get("profile_limits") or {"quick": 150, "full": 1200}
    total_chars = sum(int(x.get("chars", 0)) for x in send)
    L: list[str] = ["# 送る前の下見", ""]

    L += ["## 1. 読んだ範囲とフォルダごとの件数(上位 20)", ""]
    for label, p in scan.get("scope", []):
        L.append(f"- 範囲: {label}  {p}")
    for folder, n in list(scan.get("top_folders", []))[:20]:
        L.append(f"- {folder}: {n} 件")
    L.append("")

    L += ["## 2. 種類ごとの件数", ""]
    for ext, n in sorted((scan.get("by_ext") or {}).items(), key=lambda kv: -kv[1]):
        L.append(f"- {ext}: {n} 件")
    L.append("")

    L += ["## 3. 送るファイルの数・字数・見積もり", "",
          f"- 送るファイル: {len(send)} 件",
          f"- 送る字数の合計: {total_chars:,} 字", ""]
    for prof in ("quick", "full"):
        n, chars, e = _est_for(send, prof, int(limits.get(prof, len(send))))
        L.append(f"- {prof}: {n} 件・{chars:,} 字を送る → `claude -p` 約 {e['calls']} 回・約 {e['minutes']} 分〔推定〕")
    L += ["- 1 回 約 60 秒・同時 3 本として計算。相手のプランの枠は〔未確認〕。", ""]

    L += ["## 4. 外した数", ""]
    ex = dict(scan.get("excluded") or {})
    for k in EXCLUDE_KEYS + [k for k in ex if k not in EXCLUDE_KEYS]:
        L.append(f"- {k}: {int(ex.get(k, 0))} 件")
    L += ["", "要確認の名前:"]
    names = list(scan.get("review_names") or [])
    L += [f"- {n}" for n in names] if names else ["- (なし)"]
    L.append("")

    L += ["## 5. 伏せた数(種類ごと)", ""]
    red = scan.get("redactions") or {}
    L += [f"- {k}: {v} 件" for k, v in red.items()] if red else ["- (なし)"]
    L += ["", WEAK, ""]

    L += ["## 6. 送るファイルの一覧", "",
          f"- 場所: {work_root / 'send_list.txt'}",
          "- メモ帳で開き、送りたくないファイルの行を消せば外れます。一覧が変わると、もう一度 はい を聞きます。", ""]

    L += ["## 7. 伏せた後の見本 3 か所(各 200 字まで)", ""]
    samples = [str(s)[:200] for s in (scan.get("samples") or [])[:3]]
    for i, s in enumerate(samples, 1):
        L += [f"{i}. {s}", ""]
    if not samples:
        L += ["- (見本なし)", ""]

    text = "\n".join(L) + "\n"
    sink.write_text(work_root / "send_list.txt",
                    SEND_LIST_HEADER + "".join(f"{x['path']}\n" for x in send))
    sink.write_text(work_root / "preview.md", text)
    return text
