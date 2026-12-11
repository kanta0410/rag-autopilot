"""`python -m autopilot.pcsetup check` でカタログを検査、`report <doctor.json>` で当日の表(Markdown)を出す。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .catalog import load_catalog, report_markdown, validate


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] not in ("check", "report"):
        print("使い方: python -m autopilot.pcsetup check | report <doctor.json> [--optional]")
        return 1
    cat = load_catalog()
    if argv[0] == "check":
        probs = validate(cat)
        for p in probs:
            print(f"× {p}")
        print(f"項目 {len(cat['items'])} 件・問題 {len(probs)} 件")
        return 0 if not probs else 2
    if len(argv) < 2:
        print("doctor の JSON を渡してください(pc_ai_doctor.ps1 -Json > doctor.json)")
        return 1
    raw = Path(argv[1]).read_bytes().decode("utf-8-sig")
    print(report_markdown(json.loads(raw), cat, include_optional="--optional" in argv), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
