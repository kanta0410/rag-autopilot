#!/usr/bin/env bash
# rag-autopilot の入口（macOS / Linux）。.venv の python で `python -m autopilot` を呼ぶだけ。引数はそのまま渡す。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export PYTHONUTF8=1
if [ -x ".venv/bin/python" ]; then
  PY=".venv/bin/python"
elif [ -f ".venv/Scripts/python.exe" ]; then
  PY=".venv/Scripts/python.exe"
else
  echo "先に bash scripts/setup.sh を実行してください（.venv が無い）。" >&2
  exit 2
fi
exec "$PY" -m autopilot "$@"
