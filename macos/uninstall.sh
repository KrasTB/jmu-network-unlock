#!/bin/bash
# JMU 夜间联网 · macOS 卸载
# 用法：./uninstall.sh [--dir /安装目录] [--purge]
# 默认把 config.txt / nic.txt / 日志备份到 ~/.jmu-network-unlock-backup-<日期>/ 再删除；
# --purge 则不备份、全部删除。
set -euo pipefail

INSTALL_DIR=""
PURGE=0

while [ $# -gt 0 ]; do
  case "$1" in
    --dir) INSTALL_DIR="$2"; shift 2 ;;
    --purge) PURGE=1; shift ;;
    -h|--help)
      echo "用法：$0 [--dir /安装目录] [--purge]"
      exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

[ "$(uname -s)" = "Darwin" ] || { echo "错误：本脚本只在 macOS 上运行。" >&2; exit 1; }

if [ -z "$INSTALL_DIR" ]; then
  if [ -d "/Applications/JMU-Network-Unlock" ]; then
    INSTALL_DIR="/Applications/JMU-Network-Unlock"
  elif [ -d "$HOME/Applications/JMU-Network-Unlock" ]; then
    INSTALL_DIR="$HOME/Applications/JMU-Network-Unlock"
  else
    echo "找不到安装目录，请用 --dir 指定。" >&2
    exit 1
  fi
fi
APP_DIR="$INSTALL_DIR/app"
UID_NOW=$(id -u)

echo "停用 launchd 任务…"
for label in com.jmu.networkunlock.startup com.jmu.networkunlock.autoswitch; do
  launchctl bootout "gui/$UID_NOW/$label" 2>/dev/null || true
  rm -f "$HOME/Library/LaunchAgents/$label.plist"
done
# 兼容旧版遗留任务名
launchctl bootout "gui/$UID_NOW/JMU_AutoSwitchHourly" 2>/dev/null || true

echo "停止正在运行的认证核心…"
if [ -x "$APP_DIR/jmusupplicant" ]; then
  sudo -n killall jmusupplicant 2>/dev/null || pkill -x jmusupplicant 2>/dev/null || true
fi

echo "删除 sudoers 白名单…"
sudo rm -f /etc/sudoers.d/jmu-network-unlock

if [ "$PURGE" = "0" ] && [ -d "$APP_DIR" ]; then
  BACKUP="$HOME/.jmu-network-unlock-backup-$(date +%Y%m%d-%H%M%S)"
  mkdir -p "$BACKUP"
  for f in config.txt nic.txt runtime.log runtime.log.1 auth_state.json switch_status.json; do
    [ -f "$APP_DIR/$f" ] && cp "$APP_DIR/$f" "$BACKUP/" 2>/dev/null || true
  done
  echo "配置与日志已备份到：$BACKUP"
fi

echo "删除安装目录与启动器…"
rm -rf "$INSTALL_DIR"
rm -rf "$(dirname "$INSTALL_DIR")/JMU 夜间联网.app"

echo "卸载完成。"
