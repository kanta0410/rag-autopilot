"""Auto PC Setup — 社長の Windows PC を、1日で「AI を自由に使って自分でアプリを作れる環境」にする(docs/AUTO_PC_SETUP.md)。

RAG の段(S0〜S8・stages.py)と同じ枠で回す: 段(T0〜T5)・点検(doctor)・dry-run が既定・同意の後だけ動く・やり直すと続きから。
- データ: `catalog.json`(入れるもの・登録するもの・止める場所)。
- 動かす所: `scripts/pc_ai_doctor.ps1`(点検と winget)・`scripts/pc_ai_env.ps1`(キーは本人が入力)。
  相手の PC にはまだ Python が無いので、動かす所は PowerShell だけで閉じる。
- ここ(Python)は、カタログの検査と、doctor の JSON から当日の表を作るだけ。PC は変えない。
"""
from .catalog import (CATALOG_PATH, STAGE_ORDER, load_catalog, report_markdown, summarize, validate)

__all__ = ["CATALOG_PATH", "STAGE_ORDER", "load_catalog", "validate", "summarize", "report_markdown"]
