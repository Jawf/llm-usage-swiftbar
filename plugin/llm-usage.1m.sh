#!/bin/bash
# <xbar.title>LLM 用量</xbar.title>
# <xbar.version>v0.1.0</xbar.version>
# <xbar.author>Jawf</xbar.author>
# <xbar.author.github>Jawf</xbar.author.github>
# <xbar.desc>在菜单栏展示大模型订阅用量（当前支持 Qoder CN），带进度条与额度明细。</xbar.desc>
# <xbar.dependencies>python3</xbar.dependencies>
# <swiftbar.hideRunInTerminal>true</swiftbar.hideRunInTerminal>
# <swiftbar.hideLastUpdated>true</swiftbar.hideLastUpdated>
# <swiftbar.refreshOnOpen>true</swiftbar.refreshOnOpen>

PROJECT_DIR="__PROJECT_DIR__"
SELF="$(cd "$(dirname "$0")" && pwd)/$(basename "$0")"
CONFIG_DIR="${LLM_USAGE_CONFIG_DIR:-$HOME/.config/llm-usage-swiftbar}"

if [ "$1" = "interval" ]; then
  case "$2" in
    30s|1m|5m|15m) ;;
    *) exit 0 ;;
  esac
  mkdir -p "$CONFIG_DIR"
  printf '%s\n' "$2" > "$CONFIG_DIR/interval"
  new="$(dirname "$SELF")/llm-usage.$2.sh"
  [ "$SELF" = "$new" ] && exit 0
  mv -f "$SELF" "$new"
  exit 0
fi

PYTHON=/usr/bin/python3
[ -x "$PYTHON" ] || PYTHON=python3

LLM_USAGE_PLUGIN_PATH="$SELF" exec "$PYTHON" "$PROJECT_DIR/bin/llm-usage-swiftbar" "$@"
