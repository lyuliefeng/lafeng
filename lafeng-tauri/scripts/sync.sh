#!/bin/sh
# 同步 Tauri 工程里的三份资源（源在旁边的仓库，避免两头改）：
#   renderer/          ← ../lafeng/renderer
#   resources/backend  ← ../dlkit/dlkit
#   resources/extension← ../lafeng/extension
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
SRC_ROOT=$(CDPATH= cd -- "$ROOT/.." && pwd)

rsync -a --delete --exclude '__pycache__' --exclude '*.pyc' "$SRC_ROOT/lafeng/renderer/" "$ROOT/renderer/"
mkdir -p "$ROOT/src-tauri/resources/backend/dlkit" "$ROOT/src-tauri/resources/extension" "$ROOT/src-tauri/assets"
rsync -a --delete --exclude '__pycache__' --exclude '*.pyc' "$SRC_ROOT/dlkit/dlkit/" "$ROOT/src-tauri/resources/backend/dlkit/"
cp "$SRC_ROOT/dlkit/pyproject.toml" "$ROOT/src-tauri/resources/backend/"
rsync -a --delete "$SRC_ROOT/lafeng/extension/" "$ROOT/src-tauri/resources/extension/"
cp "$SRC_ROOT/lafeng/assets/trayTemplate@2x.png" "$ROOT/src-tauri/assets/"
echo "synced: renderer / backend / extension"
