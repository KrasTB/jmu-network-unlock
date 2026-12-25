#!/bin/sh
# 在 macOS 上构建 jmusupplicant（认证核心）。
# 用法：./build.sh [--src /path/to/jmu-network-unlock] [--out DIR]
# 流程：复制原仓库 core/src 到临时目录 -> 打 macOS 补丁 -> 加入 macOS 新增文件
#      -> 系统 clang 编译 -> 链接系统 libpcap。原仓库不做任何改动。
# 必须在 MacBook 上运行（需要 Xcode Command Line Tools 与 macOS SDK）。
set -eu

PKG_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
SRC=""
OUT="$PKG_DIR/build"

while [ $# -gt 0 ]; do
  case "$1" in
    --src) SRC="$2"; shift 2 ;;
    --out) OUT="$2"; shift 2 ;;
    -h|--help)
      echo "用法：$0 [--src /path/to/jmu-network-unlock] [--out DIR]"
      exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

if [ -z "$SRC" ]; then
  # 仓库内布局：macos/ 的上一级就是仓库根目录；独立分发布局：原仓库在相邻目录。
  if [ -d "$PKG_DIR/../core/src" ]; then SRC="$PKG_DIR/..";
  else SRC="$PKG_DIR/../jmu-network-unlock"; fi
fi

if [ "$(uname -s)" != "Darwin" ]; then
  echo "错误：本脚本只在 macOS 上运行。" >&2
  exit 1
fi

CC=${CC:-clang}
if ! command -v "$CC" >/dev/null 2>&1; then
  echo "错误：找不到 $CC，请先安装 Xcode Command Line Tools：xcode-select --install" >&2
  exit 1
fi

# 系统 libpcap 头文件随 CLT 提供；找不到就报错，不要自己装第三方 pcap。
SDK_PATH=$(xcrun --show-sdk-path 2>/dev/null || true)
PCAP_H=""
for cand in "$SDK_PATH/usr/include/pcap/pcap.h" \
            /Library/Developer/CommandLineTools/SDKs/MacOSX.sdk/usr/include/pcap/pcap.h \
            /usr/include/pcap/pcap.h; do
  if [ -n "$cand" ] && [ -f "$cand" ]; then PCAP_H="$cand"; break; fi
done
if [ -z "$PCAP_H" ]; then
  echo "错误：找不到系统 libpcap 头文件，请安装 Xcode Command Line Tools：xcode-select --install" >&2
  exit 1
fi
echo "libpcap 头文件：$PCAP_H"

if [ ! -d "$SRC/core/src" ]; then
  echo "错误：找不到原仓库核心源码：$SRC/core/src" >&2
  echo "请用 --src 指定 KrasTB/jmu-network-unlock 的本地路径。" >&2
  exit 1
fi

STAGE=$(mktemp -d -t jmu-core-build)
trap 'rm -rf "$STAGE"' EXIT INT TERM
echo " staging 目录：$STAGE"

cp -R "$SRC/core/src" "$STAGE/src"
cp "$PKG_DIR/core/macos_nic.c" "$STAGE/src/macos_nic.c"
cp "$PKG_DIR/core/macos_nic.h" "$STAGE/src/macos_nic.h"

echo "打 macOS 补丁…"
python3 "$PKG_DIR/core/patch_core.py" "$STAGE/src"

mkdir -p "$OUT"
OBJDIR="$STAGE/obj"
mkdir -p "$OBJDIR"

# -I core/macos_compat 优先：其中的 sys/malloc.h 垫片会遮掉 macOS 内核专用的同名头。
# -include core/macos_compat.h：保证 u_char 等类型在每个编译单元可见。
# -Wno-deprecated-declarations：daemon() 在 macOS 上已废弃但仍可用。
CFLAGS="-O2 -Wall -Wno-deprecated-declarations -I$STAGE/src -I$STAGE/src/mentohust_encryption -I$PKG_DIR/core/macos_compat -include $PKG_DIR/core/macos_compat.h"

OBJS=""
for f in "$STAGE"/src/*.c "$STAGE"/src/mentohust_encryption/*.c; do
  base=$(basename "$f" .c)
  echo "编译 $base.c"
  # shellcheck disable=SC2086
  $CC $CFLAGS -c "$f" -o "$OBJDIR/$base.o"
  OBJS="$OBJS $OBJDIR/$base.o"
done

echo "链接…"
# shellcheck disable=SC2086
$CC -o "$OUT/jmusupplicant" $OBJS -lpcap -liconv
chmod 755 "$OUT/jmusupplicant"

echo "构建成功：$OUT/jmusupplicant"
shasum -a 256 "$OUT/jmusupplicant"
echo "下一步：./install.sh（会调用本脚本并完成安装）"
