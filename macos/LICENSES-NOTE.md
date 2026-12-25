# 许可证说明

本目录不复制仓库根目录的许可证原文（见下文“必须随附的文件”），只说明范围。
单独分发 `macos/` 目录时，**必须**把下列文件一并带上，不得删除源码里的版权头。

## 各部分许可

| 部分 | 许可 | 说明 |
|---|---|---|
| 本移植包新写的 Python / Shell / launchd 文件（`app/`、`install.sh`、`uninstall.sh`、`build.sh`、`launchd/`、`core/patch_core.py`） | MIT | 与上游自有界面及脚本一致 |
| 本移植包新写的 C 文件（`core/macos_nic.c`、`core/macos_compat.h`、`core/macos_compat/sys/malloc.h`） | GPL-3.0-or-later | 它们链接进认证核心，随核心按 GPLv3 分发 |
| 认证核心整体（含上游 jmuSupplicant 的 Apache-2.0 代码、MentoHUST 相关实现及 GPL-3.0-or-later 的第三方加密实现） | **组合核心按 GPL-3.0-or-later 分发** | 核心源码在仓库根目录 `core/src/`（含 `mentohust_encryption/`），`install.sh` 会把许可证文件复制到安装目录的 `许可/` 文件夹 |

## 必须随附的文件（来自仓库根目录，不得删除）

- `LICENSE`（MIT，全文）
- `NOTICE.md`（许可范围与第三方归属说明）
- `licenses/` 目录全部文件（含 GPL-3.0-or-later、LGPL-2.1-or-later、Apache-2.0、Tcl 许可等）
- 上游来源：ShanQincheng/jmuSupplicant（Apache-2.0）；MentoHUST 相关实现；L. Peter Deutsch / Aladdin Enterprises 的 MD5 实现；Gabriel A. Petursson 的 `ampheck.h` / `rjripemd128`（GPL-3.0-or-later）；Aleksey Kravchenko 的 RHash 代码；RSA Data Security 的 MD5 代码。各自原始版权头保留在源码文件中。

## 不随附的东西

- Npcap：macOS 不需要，构建只用系统 libpcap。
- libiconv：macOS 的 iconv 在 libSystem 里，不需要单独的 DLL 或源码包。
- Python / Tcl-Tk：用户本机自带或自行安装，不由本目录分发。
