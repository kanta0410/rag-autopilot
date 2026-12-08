"""同意は 2 回(設計 3.6)。

- consent1: 画面で「はい」と打ったときだけ True(y・yes・空は False)。
- grant_consent2: pc-kb.yaml の send_to_claude が True、かつ「はい」のときだけ。send_list.txt のハッシュを consent2.json に残す。
  yes(--yes)は効かない。一覧が変われば consent2_valid は False(聞き直す)。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

CONSENT2_FILE = "consent2.json"
SEND_LIST_FILE = "send_list.txt"

Q1 = "この範囲を手元で読みます。外には送りません。よければ「はい」と打ってください: "
Q2 = "下見の内容を Claude(Anthropic)に送ります。よければ「はい」と打ってください: "


def _is_hai(ans) -> bool:
    return str(ans or "").strip() == "はい"


def consent1(ask) -> bool:
    return _is_hai(ask(Q1))


def read_send_list(sink, work_root) -> list[str]:
    text = sink.read_text(work_root / SEND_LIST_FILE, default="") or ""
    out = []
    for line in text.split("\n"):
        s = line.strip()
        if s and not s.startswith("#"):
            out.append(s)
    return out


def send_list_hash(sink, work_root) -> str:
    """送る一覧の行 + 中身(texts.jsonl: 元のハッシュ・伏せた後の字数)に結びつける。
    一覧が同じでも、ファイルの中身が変わって pc-scan をやり直したら聞き直す(監査 P15)。"""
    h = hashlib.sha256("\n".join(read_send_list(sink, work_root)).encode("utf-8"))
    idx = sink.read_text(work_root / "texts.jsonl", default="") or ""
    if idx:
        h.update(b"\n--texts--\n" + idx.encode("utf-8"))
    return h.hexdigest()


def grant_consent2(sink, work_root, pc_cfg: dict, ask, yes: bool = False) -> bool:
    """yes は使わない(飛ばせない)。問いは必ず出す。"""
    ok = _is_hai(ask(Q2))
    if not (pc_cfg or {}).get("send_to_claude") is True or not ok:
        return False
    rec = {"send_list_sha256": send_list_hash(sink, work_root),
           "n_files": len(read_send_list(sink, work_root)),
           "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    sink.write_text(work_root / CONSENT2_FILE, json.dumps(rec, ensure_ascii=False, indent=2) + "\n")
    return True


def consent2_valid(sink, work_root, pc_cfg: dict) -> bool:
    if (pc_cfg or {}).get("send_to_claude") is not True:
        return False
    raw = sink.read_text(work_root / CONSENT2_FILE)
    if not raw:
        return False
    try:
        rec = json.loads(raw)
    except ValueError:
        return False
    return rec.get("send_list_sha256") == send_list_hash(sink, work_root)
