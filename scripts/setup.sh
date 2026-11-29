#!/usr/bin/env bash
# 初回の準備（macOS / Linux）。.venv を作り、依存を入れる。--dry-run は何も入れず、選ばれる Python と入れる順だけ出す。
#   bash scripts/setup.sh --dry-run
#   bash scripts/setup.sh                  # 入れる
#   bash scripts/setup.sh --download-model # 埋め込みモデル（約 130MB）も先に落とす
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

DRY_RUN=0
DOWNLOAD_MODEL=0
for arg in "$@"; do
  case "$arg" in
    --dry-run) DRY_RUN=1 ;;
    --download-model) DOWNLOAD_MODEL=1 ;;
    *) echo "知らない引数: $arg" >&2; exit 1 ;;
  esac
done

OS="$(uname -s)"
TORCH_INDEX="https://download.pytorch.org/whl/cpu"

# (1) 3.11 以上の Python を探す（python3.13 → 3.12 → 3.11 → python3 の順）。古い python3 では進まない。
PY=""
PY_VER=""
for cand in python3.13 python3.12 python3.11 python3; do
  if command -v "$cand" >/dev/null 2>&1; then
    ver="$("$cand" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)"
    case "$ver" in
      3.1[1-9]|3.[2-9][0-9]) PY="$cand"; PY_VER="$ver"; break ;;
    esac
  fi
done
if [ -z "$PY" ]; then
  echo "Python 3.11 以上が見つかりません。入れ方の例: macOS は brew install python@3.13 / Ubuntu は sudo apt install python3.13 venv（無ければ公式の配布物）。" >&2
  exit 2
fi

# (7) 空き容量の目安（止めない。数字は目安）
FREE_KB="$(df -Pk "$ROOT" 2>/dev/null | awk 'NR==2 {print $4}' || echo 0)"
FREE_GB=$(( ${FREE_KB:-0} / 1024 / 1024 ))
if [ "$FREE_GB" -lt 10 ]; then
  echo "注意: 空きが約 ${FREE_GB}GB です（目安 10GB。torch とモデルで足りないことがあります）。" >&2
fi

if [ "$OS" = "Linux" ]; then
  TORCH_CMD="pip install torch --index-url $TORCH_INDEX"
else
  TORCH_CMD="pip install torch（既定の配布物）"
fi

if [ "$DRY_RUN" = "1" ]; then
  echo "[dry-run] 実際には入れません"
  echo "  選んだ Python: $PY ($PY_VER)"
  echo "  OS: $OS"
  echo "  入れる順:"
  echo "    1. .venv を作る（無ければ）"
  echo "    2. $TORCH_CMD"
  echo "    3. pip install -r requirements-dev.txt"
  echo "    4. pip install -e . --no-deps"
  if [ "$DOWNLOAD_MODEL" = "1" ]; then
    echo "    5. 埋め込みモデルを落とす（--download-model）"
  fi
  if [ "$OS" = "Linux" ]; then
    echo "  index: $TORCH_INDEX（Linux は CPU 版の torch）"
  else
    echo "  index: 既定（macOS は既定の配布物）"
  fi
  exit 0
fi

# (2) .venv
if [ ! -x ".venv/bin/python" ]; then
  "$PY" -m venv .venv
fi
VPY=".venv/bin/python"

# (3) Linux は CPU 版 torch を先に（GPU 版の大きな配布物を避ける）。macOS は既定のまま
if [ "$OS" = "Linux" ]; then
  "$VPY" -m pip install torch --index-url "$TORCH_INDEX"
fi

# (4) 開発用の依存（失敗は止める）
"$VPY" -m pip install -r requirements-dev.txt
"$VPY" -m pip install -e . --no-deps

# (5) 埋め込みモデル
if [ "$DOWNLOAD_MODEL" = "1" ]; then
  "$VPY" -c "from ragkit.embed import get_embedder; e = get_embedder(); print('model ok dim=', e.dim)"
fi

mkdir -p data/docs
echo ""
echo "できました。次: 資料を data/docs に入れて  bash scripts/ap.sh init  →  consent を決めて  →  bash scripts/ap.sh quickstart"
