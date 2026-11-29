"""漏れの見張り（DESIGN 6章の層 6）。毎周、変更の差分と改善役の出力に held-out の断片が無いかを調べる。

見るもの: held-out の質問・答え・写しの 12字以上の一致 / 質問 ID / 保管庫のパス / カナリア（保管庫に入れた合い言葉 3つ）。
1つでも出たら、戻して run を止める（呼ぶ側 = cycle.py）。出た断片そのものは記録に書かない（広げないため）。
"""
from __future__ import annotations

import hashlib

from autopilot import vault


def _label(hit: str) -> str:
    return "leak#" + hashlib.sha256(hit.encode("utf-8")).hexdigest()[:8]


def scan_texts(sources: dict[str, str]) -> list[str]:
    """sources: {どこから: 文字列}。見つかったものを「どこから: leak#ハッシュ」の一覧で返す（空なら漏れなし）。"""
    out: list[str] = []
    for name, text in sources.items():
        if not text:
            continue
        try:
            hits = vault.find_leaks(text)
        except RuntimeError:        # 保管庫が選ばれていない = 見張る held-out が無い
            return out
        for hit in hits:
            out.append(f"{name}: {_label(hit)}")
    return out


def scan_change(added_lines: dict[str, list[str]], improver_text: str = "", extra: dict[str, str] | None = None) -> list[str]:
    """足した行（ファイルごと）と改善役の出力を調べる。"""
    src = {f"差分 {p}": "\n".join(lines) for p, lines in added_lines.items()}
    src["改善役の出力"] = improver_text or ""
    src.update(extra or {})
    return scan_texts(src)
