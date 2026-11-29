"""出来事の記録 `.autopilot/events.jsonl`（追記だけ。1行 = 時刻・段・出来事・数字）。本文（資料・プロンプト）は書かない。"""
from __future__ import annotations

import json
import time
from pathlib import Path


class EventLog:
    def __init__(self, path):
        self.path = Path(path)

    def append(self, stage: str, event: str, **numbers) -> dict:
        row = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "stage": stage, "event": event, **numbers}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        return row

    def read(self) -> list[dict]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out
