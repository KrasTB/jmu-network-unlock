#!/bin/bash
# JMU 夜间联网 · macOS 一键安装
# 用法：./install.sh [--src /path/to/jmu-network-unlock] [--dir /安装目录] [--no-build]
# 做的事情（每一步都会打印说明）：
#   1. 检查 macOS / Xcode CLT / Python 3.12 + tkinter / 系统 libpcap
#   2. 调用 build.sh 编译认证核心 jmusupplicant（系统 clang + 系统 libpcap）
#   3. 安装到 /Applications/JMU-Network-Unlock（不可写时用 ~/Applications/...）
#   4. 生成双击启动的「JMU 夜间联网.app」
#   5. 写 /etc/sudoers.d/jmu-network-unlock：只允许当前用户免密以 root 运行
#      这一个核心二进制（BPF 收发原始报文必须 root；界面本身以普通用户运行）
#   6. 生成 config.txt（模板值，必须改成自己的账号密码，权限 600）
#   7. 安装 launchd 模板到 ~/Library/LaunchAgents（默认不启用，在界面里开启）
set -euo pipefail

PKG_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
SRC=""
if [ -d "$PKG_DIR/../core/src" ]; then SRC="$PKG_DIR/..";
else SRC="$PKG_DIR/../jmu-network-unlock"; fi
INSTALL_DIR=""
NO_BUILD=0

while [ $# -gt 0 ]; do
  case "$1" in
    --src) SRC="$2"; shift 2 ;;
    --dir) INSTALL_DIR="$2"; shift 2 ;;
    --no-build) NO_BUILD=1; shift ;;
    -h|--help)
      echo "用法：$0 [--src /path/to/jmu-network-unlock] [--dir /安装目录] [--no-build]"
      exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

[ "$(uname -s)" = "Darwin" ] || { echo "错误：本脚本只在 macOS 上运行。" >&2; exit 1; }

echo "== 1/8 检查前置要求 =="
if ! xcode-select -p >/dev/null 2>&1; then
  echo "未安装 Xcode Command Line Tools，请先运行：xcode-select --install" >&2
  exit 1
fi
echo "Xcode CLT：$(xcode-select -p)"

PYTHON_BIN=""
for cand in python3.12 python3; do
  if command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 12) else 1)" 2>/dev/null; then
      PYTHON_BIN=$(command -v "$cand")
      break
    fi
  fi
done
if [ -z "$PYTHON_BIN" ]; then
  echo "错误：找不到带 tkinter 的 Python 3.12。" >&2
  echo "请从 python.org 安装 Python 3.12，或：brew install python@3.12 python-tk@3.12" >&2
  exit 1
fi
echo "Python：$PYTHON_BIN ($("$PYTHON_BIN" --version 2>&1))，tkinter 可用"

if [ ! -f /usr/lib/libpcap.dylib ] && ! ls /Library/Developer/CommandLineTools/SDKs/*/usr/lib/libpcap.tbd >/dev/null 2>&1; then
  echo "错误：找不到系统 libpcap（/usr/lib/libpcap.dylib 或 SDK 里的 libpcap.tbd），请重装 Xcode CLT。" >&2
  exit 1
fi
echo "系统 libpcap：可用"

if [ ! -d "$SRC" ] || [ ! -d "$SRC/core/src" ]; then
  echo "错误：找不到原仓库：$SRC（需要其中的 core/src 与许可证文件）。" >&2
  echo "请用 --src 指定 KrasTB/jmu-network-unlock 的本地路径。" >&2
  exit 1
fi

if [ -z "$INSTALL_DIR" ]; then
  if [ -w /Applications ] || sudo -n true 2>/dev/null; then
    INSTALL_DIR="/Applications/JMU-Network-Unlock"
  else
    INSTALL_DIR="$HOME/Applications/JMU-Network-Unlock"
  fi
fi
APP_DIR="$INSTALL_DIR/app"
echo "安装目录：$INSTALL_DIR"

echo "== 2/8 构建认证核心 =="
if [ "$NO_BUILD" = "1" ]; then
  [ -x "$PKG_DIR/build/jmusupplicant" ] || { echo "错误：--no-build 但找不到 $PKG_DIR/build/jmusupplicant，请先跑 ./build.sh。" >&2; exit 1; }
else
  sh "$PKG_DIR/build.sh" --src "$SRC" --out "$PKG_DIR/build"
fi

echo "== 3/8 复制程序文件 =="
if [ -w "$(dirname "$INSTALL_DIR")" ]; then
  mkdir -p "$APP_DIR"
else
  sudo mkdir -p "$APP_DIR"
  sudo chown "$USER:staff" "$INSTALL_DIR" "$APP_DIR"
fi
cp "$PKG_DIR"/app/*.py "$APP_DIR/"
cp "$PKG_DIR/app/holidays.txt" "$APP_DIR/"
cp "$PKG_DIR/app/config.txt.example" "$APP_DIR/"
cp "$PKG_DIR/build/jmusupplicant" "$APP_DIR/jmusupplicant"
cp "$PKG_DIR/README.md" "$PKG_DIR/PORTING-NOTES.md" "$PKG_DIR/LICENSES-NOTE.md" "$INSTALL_DIR/"
mkdir -p "$INSTALL_DIR/许可"
cp "$SRC/LICENSE" "$SRC/NOTICE.md" "$INSTALL_DIR/许可/" 2>/dev/null || echo "警告：原仓库缺少 LICENSE/NOTICE.md，请手动补齐。" >&2
cp "$SRC"/licenses/* "$INSTALL_DIR/许可/" 2>/dev/null || echo "警告：原仓库缺少 licenses/，请手动补齐。" >&2
echo "程序文件已复制。"

echo "== 4/8 设置文件权限 =="
# 安装目录归用户所有（配置、日志要可写）；核心二进制归 root 所有、不可写，
# 否则 sudoers 白名单等于免密 root 漏洞。核心更新请走 install.sh / build.sh。
sudo chown -R "$USER:staff" "$INSTALL_DIR" 2>/dev/null || chown -R "$USER:staff" "$INSTALL_DIR"
sudo chown root:wheel "$APP_DIR/jmusupplicant"
sudo chmod 755 "$APP_DIR/jmusupplicant"
if [ ! -f "$APP_DIR/config.txt" ]; then
  cp "$APP_DIR/config.txt.example" "$APP_DIR/config.txt"
  echo "已生成 config.txt（模板值），请务必改成自己的账号密码。"
fi
chmod 600 "$APP_DIR/config.txt" 2>/dev/null || true

echo "== 5/8 生成启动器 App =="
APP_BUNDLE_DIR="$(dirname "$INSTALL_DIR")"
BUNDLE="$APP_BUNDLE_DIR/JMU 夜间联网.app"
mkdir -p "$BUNDLE/Contents/MacOS"
cat > "$BUNDLE/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key><string>JMU 夜间联网</string>
  <key>CFBundleIdentifier</key><string>xyz.openjmu.network-unlock</string>
  <key>CFBundleName</key><string>JMU 夜间联网</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1.3-macos1</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST
cat > "$BUNDLE/Contents/MacOS/JMU 夜间联网" <<EOF
#!/bin/sh
# JMU 夜间联网启动器（install.sh 生成）。界面以普通用户运行；
# 认证核心由程序内部经 sudo -n 以 root 启动。
exec "$PYTHON_BIN" "$APP_DIR/launcher.py" >> "$APP_DIR/launcher-stdout.log" 2>&1
EOF
chmod +x "$BUNDLE/Contents/MacOS/JMU 夜间联网"
echo "启动器：$BUNDLE"

echo "== 6/8 配置免密 sudo（放行核心二进制 + kill -TERM/-KILL 停核心） =="
SUDOERS_FILE="/etc/sudoers.d/jmu-network-unlock"
SUDOERS_LINE="$USER ALL=(root) NOPASSWD: $APP_DIR/jmusupplicant *, /bin/kill -TERM *, /bin/kill -KILL *"
echo "$SUDOERS_LINE" | sudo tee "$SUDOERS_FILE" >/dev/null
sudo chmod 0440 "$SUDOERS_FILE"
if ! sudo visudo -cf "$SUDOERS_FILE" >/dev/null; then
  echo "错误：sudoers 文件校验失败，已删除该文件，请检查后重跑安装。" >&2
  sudo rm -f "$SUDOERS_FILE"
  exit 1
fi
echo "sudoers 已写入并校验通过：$SUDOERS_FILE"
echo "  内容：$SUDOERS_LINE"
echo "  注意：不要把该文件改宽（如改成 ALL），不要替换核心二进制。"

echo "== 7/8 安装 launchd 模板（默认不启用） =="
LAUNCHD_DIR="$HOME/Library/LaunchAgents"
mkdir -p "$LAUNCHD_DIR"
for name in startup autoswitch; do
  sed -e "s#__PYTHON_BIN__#$PYTHON_BIN#g" -e "s#__APP_DIR__#$APP_DIR#g" \
    "$PKG_DIR/launchd/com.jmu.networkunlock.$name.plist" \
    > "$LAUNCHD_DIR/com.jmu.networkunlock.$name.plist"
  echo "已安装：$LAUNCHD_DIR/com.jmu.networkunlock.$name.plist（未启用，在界面设置里开启）"
done

echo "== 8/8 预检 =="
echo "本机有线网口："
networksetup -listallhardwareports 2>/dev/null | grep -i -A2 -B1 "ethernet\|USB" | head -30 || echo "  （未识别到有线网口，请插好 USB 转网口适配器）"
if pgrep -x eapolclient >/dev/null 2>&1; then
  echo "警告：系统 802.1X 客户端 eapolclient 正在运行，它会和本程序争抢认证。"
  echo "请在「系统设置 → 网络」里选中该有线网口，删除其 802.1X 配置后再使用。"
else
  echo "系统 802.1X 客户端未运行（正常）。"
fi

echo ""
echo "安装完成。"
echo "下一步："
echo "  1. 编辑 $APP_DIR/config.txt，改成自己的账号、密码、运营商（文件权限 600，不要外传）。"
echo "  2. 双击「JMU 夜间联网.app」，插好网线，在「设置 → 认证网卡」确认选中有线网卡，点「重新认证」。"
echo "  3. 首次使用请先在正常时段验证运营商认证，再在夜间时段验证夜间方案。"
