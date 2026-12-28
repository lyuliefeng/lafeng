#!/bin/sh
# 把 `dl` 挂到 PATH 里：优先 ~/.local/bin（无需 sudo），没有则 /opt/homebrew/bin。
set -eu

DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
TARGET="$DIR/bin/dl"
chmod +x "$TARGET"

if [ -w /opt/homebrew/bin ]; then
  BINDIR=/opt/homebrew/bin
else
  BINDIR="$HOME/.local/bin"
  mkdir -p "$BINDIR"
fi

ln -sfn "$TARGET" "$BINDIR/dl"
echo "已链接: $BINDIR/dl -> $TARGET"

# 自检依赖（dlkit 也会去独立运行时目录找）
RT="$HOME/.local/share/dlkit/runtime/bin"
for tool in aria2c yt-dlp ffmpeg; do
  if command -v "$tool" >/dev/null 2>&1; then
    echo "  ✓ ${tool}  ($(command -v "$tool"))"
  elif [ -x "$RT/$tool" ]; then
    echo "  ✓ ${tool}  （独立运行时 ${RT}/${tool}）"
  else
    case "$tool" in
      aria2c) echo "  ✗ aria2c  （brew install aria2）" ;;
      yt-dlp) echo "  ✗ yt-dlp  （brew install yt-dlp）" ;;
      ffmpeg) echo "  ✗ ffmpeg  （brew install ffmpeg）" ;;
    esac
  fi
done
command -v hf >/dev/null 2>&1 && echo "  ✓ hf" || echo "  · hf 未在 PATH（HuggingFace 任务需要；dl doctor 会去常见 conda 目录找）"

case ":$PATH:" in
  *":$BINDIR:"*) ;;
  *) echo "提示：$BINDIR 还不在 PATH 里，把它加进 ~/.zshrc 后才能直接敲 dl" ;;
esac
