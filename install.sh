#!/bin/bash
# Install (or update) the LLM usage plugin into SwiftBar's plugin folder.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
PLUGIN_DIR="${SWIFTBAR_PLUGIN_DIR:-$(defaults read com.ameba.SwiftBar PluginDirectory 2>/dev/null || true)}"
if [ -z "$PLUGIN_DIR" ]; then
  PLUGIN_DIR="$HOME/Library/Application Support/SwiftBar/Plugins"
fi
PLUGIN_DIR="${PLUGIN_DIR/#\~/$HOME}"
mkdir -p "$PLUGIN_DIR"

CONFIG_DIR="${LLM_USAGE_CONFIG_DIR:-$HOME/.config/llm-usage-swiftbar}"
INTERVAL="1m"
if [ -f "$CONFIG_DIR/interval" ]; then
  saved="$(cat "$CONFIG_DIR/interval" 2>/dev/null || true)"
  case "$saved" in
    30s|1m|5m|15m) INTERVAL="$saved" ;;
  esac
fi

TARGET="$PLUGIN_DIR/llm-usage.$INTERVAL.sh"
for existing in "$PLUGIN_DIR"/llm-usage.*.sh; do
  [ -e "$existing" ] || continue
  [ "$existing" = "$TARGET" ] && continue
  rm -f "$existing"
done

tmp="$TARGET.tmp"
sed "s|__PROJECT_DIR__|$ROOT|g" "$ROOT/plugin/llm-usage.1m.sh" > "$tmp"
chmod +x "$tmp"
mv -f "$tmp" "$TARGET"

echo "Installed: $TARGET"
echo "Project:   $ROOT"
