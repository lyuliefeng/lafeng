#!/bin/sh
# macOS 27 上 Tauri 自带的 bundle_dmg.sh 会被 hdiutil 的弃用警告打断（grep 解析失败），
# 所以先 `tauri build --bundles app` 出 .app，再用本脚本做 dmg（与 Tauri 产物同布局）。
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
VERSION=$(python3 -c 'import json;print(json.load(open("'"$ROOT"'/package.json"))["version"])')
APP="$ROOT/src-tauri/target/release/bundle/macos/拉风.app"
OUT="$ROOT/dist/lafeng-${VERSION}-arm64.dmg"

[ -d "$APP" ] || { echo "找不到 $APP，先运行 tauri build --bundles app"; exit 1; }
mkdir -p "$ROOT/dist"
STAGE=$(mktemp -d /tmp/lafeng-dmg.XXXXXX)
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "拉风 ${VERSION}" -srcfolder "$STAGE" -ov -format UDZO -fs HFS+ "$OUT" >/dev/null
rm -rf "$STAGE"
hdiutil verify "$OUT" 2>&1 | tail -1
ls -lh "$OUT"
