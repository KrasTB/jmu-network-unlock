# JMU 夜间联网 · macOS 版

把集美大学校园网夜间联网工具（本仓库 Windows 版）移植到 macOS，在 MacBook 上运行。原 Windows 版用 Npcap，macOS 版改用系统自带 libpcap（BPF），其余认证原理、时间规则、配置文件格式与 Windows 版一致。

> **状态说明（实验性）**：已在一台 MacBook Pro（Apple Silicon，macOS 27.3）上完成编译与安装实测：Xcode Command Line Tools + Python 3.12 环境下 `install.sh` 可跑通，USB-C 网口识别为 `en6` 且链路正常；期间修复了 SDK 内 `libpcap.tbd` 识别、链接缺 `-liconv`、`RT_ROUNDUP` 缺失、sudoers 未放行停核心的 `kill` 四个问题（均已包含在本目录代码中）。
> **尚未确认**：普通时段运营商认证与夜间方案的真实 802.1X 握手结果、与代理软件（如 Shadowrocket）共存情况。首次使用请先在正常时段验证，再在夜间验证；不要在考试、作业截止等关键时间点第一次尝试。遇到问题请附 `app/runtime.log`（已自动隐藏账号密码，发送前仍请检查）开 Issue 排查。

## 原理（一句话）

程序用系统自带的 libpcap（BPF）在有线网卡上收发锐捷 802.1X（EAPOL，EtherType `0x888E`）报文，完成认证。夜间方案分两步：先用办公区认证 IP（如 `172.20.x.x`）完成教育网认证，再用网卡真实地址 + 所选运营商做第二阶段认证。时间规则见下文。

MacBook 没有内置网口，必须用 **USB-C 转网口适配器**（或扩展坞网口），Wi-Fi 不能用。

## 前置要求

| 项目 | 要求 |
|---|---|
| 系统 | macOS 13 Ventura 或更高（Apple Silicon / Intel 均可） |
| 命令行工具 | Xcode Command Line Tools（提供系统 clang 与 libpcap 头文件） |
| Python | Python 3.12（含 tkinter，建议 python.org 安装包或 Homebrew `python@3.12` + `python-tk@3.12`） |
| 网卡 | USB-C 转千兆网口适配器（或扩展坞网口），网线接宿舍有线口 |
| 账号 | 自己的集美大学校园网账号（学号 + 密码） |
| 仓库源码 | 本仓库完整源码（`build.sh` 需要仓库根目录的 `core/src` 与许可证文件；只下载 `macos/` 目录不够） |

检查命令（在 MacBook 终端里跑）：

```bash
xcode-select -p            # 应输出 /Library/Developer/CommandLineTools 或 Xcode 路径
python3 --version          # 3.12.x
python3 -c "import tkinter; print('tk ok')"
ls /usr/lib/libpcap.dylib  # 系统 libpcap，应存在
```

## 安装步骤

```bash
# 1. 克隆本仓库（需要完整源码，macOS 版在 macos/ 子目录）
git clone https://github.com/KrasTB/jmu-network-unlock.git
cd jmu-network-unlock/macos

# 2. 一键安装（会编译核心、装启动器、配免密 sudo 与 launchd 模板）
bash install.sh
#    核心源码不在仓库根目录时：bash install.sh --src /path/to/jmu-network-unlock
```

`install.sh` 会做这些事（每一步都会打印说明，可随时 Ctrl+C 中断）：

1. 检查 macOS、Xcode CLT、Python 3.12 + tkinter、系统 libpcap；
2. 调用 `build.sh` 编译认证核心 `jmusupplicant`（系统 clang + 系统 libpcap，不需要 Npcap）；
3. 把程序装到 `/Applications/JMU-Network-Unlock/`（不可写时改用 `~/Applications/JMU-Network-Unlock/`）；
4. 生成双击启动的 `/Applications/JMU 夜间联网.app`；
5. 写 `/etc/sudoers.d/jmu-network-unlock`，允许当前用户**免密以 root 运行核心二进制**，并放行 `/bin/kill -TERM/-KILL` 用于停止以 root 运行的核心（BPF 收发原始报文必须 root；GUI 本身以普通用户运行）。该文件由 `visudo -cf` 校验后才生效。注意 kill 放行范围较宽，介意者请先看下文风险提示；
6. 生成 `config.txt`（模板值，必须改成自己的账号密码，权限 600）；
7. 安装 launchd 模板到 `~/Library/LaunchAgents/`（默认不启用，在界面里按需开启）；
8. 预检：列出本机有线网口、检查系统 802.1X 客户端是否在运行（见下文）。

卸载：`bash uninstall.sh`（可加 `--purge` 连配置和日志一起删）。

## 首次配置与使用

1. 双击 **JMU 夜间联网.app**（或在终端跑 `python3 /Applications/JMU-Network-Unlock/app/launcher.py`）。
2. 首次打开会弹出设置：填**自己的校园网账号、密码**、办公区认证 IP（默认已随机填一个 `172.20.x.x` 候选地址）、掩码（默认 `255.255.0.0`）、运营商（教育网 / 联通 / 移动 / 电信，按自己宽带绑定选）。
3. 插好网线与转接器，在「设置 → 认证网卡」里确认选中的是有线网卡（应显示为 `en5`/`en6`/`en7` 之类的 BSD 设备名，不是 `en0` Wi-Fi）。
4. 点「重新认证」：正常时段按所选运营商认证；夜间时段（或点「夜间认证」）走夜间方案。认证成功后界面显示「有线可上网 · 已验证」。
5. 「停止代理并恢复默认网络」：停掉本项目全部认证进程与自动任务，打开校园网正常认证入口（`http://10.8.2.2/`）。

最简模式：设置里启用后，下次双击只做一次认证（已联网就退出），不打开主窗口；按住 Shift 双击或用 `--full` 参数可回到完整界面。

## 时间规则

- 周一至周四、周日 **23:00**，周五至周六 **24:00** 进入夜间时段，次日 **06:00** 恢复；提前 **8 分钟**开始准备切换（周日 23:00 为上游 PR #2 实测修正）。
- 06:00 后每半小时，若仍在使用夜间方案，会静默访问 `10.8.2.2` 并尝试恢复运营商；每天最多 4 次，成功即停，失败则回退夜间连接。
- 节假日不切换：按学校通知维护 `app/holidays.txt`（一行一个 `YYYY-MM-DD`，当前附表为 2027 年，与仓库根目录 `app/holidays.txt` 同步）。
- **全天夜间认证（可选）**：在安装目录的 `app/` 下放一个空文件 `always_bypass.flag`，则所有时段都按夜间方案（办公区 IP + 教育网）认证，不再切运营商、不再早间恢复，界面「重新认证」和登录自动认证也都走夜间方案。删掉该文件即恢复按时段切换。注意白天也走教育网出口，速度与可达范围可能不如运营商。

## 自动功能（launchd，替代 Windows 计划任务）

| 功能 | 对应任务 | 说明 |
|---|---|---|
| 登录后自动认证 | `com.jmu.networkunlock.startup` | 登录后跑一次 `--startup-guard`，最多重试 3 次 |
| 自动切换 | `com.jmu.networkunlock.autoswitch` | 每 2 分钟跑一次 `--auto-switch`，只在夜间/准备时段或运营商恢复窗口内真正动作 |

两者都在界面「设置」里开关，`install.sh` 默认不启用。手动管理：

```bash
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.jmu.networkunlock.startup.plist
launchctl bootout gui/$(id -u)/com.jmu.networkunlock.startup
launchctl print gui/$(id -u)/com.jmu.networkunlock.autoswitch   # 查看状态
```

## 常见问题

**Q：提示“系统 802.1X 客户端正在运行”怎么办？**
macOS 自带的 `eapolclient` 会和本程序争抢同一网口的 802.1X 认证。**不要在「系统设置 → 网络」里给该有线网口配置 802.1X**：选中该有线服务 → 高级/更多选项 → 如有 802.1X 配置文件请删除；也不要安装学校下发的 802.1X 描述文件到这个网口上。删完后确认 `pgrep -x eapolclient` 没有输出，再重新认证。

**Q：USB 网口插上后不识别？**
先看 `networksetup -listallhardwareports` 里有没有该网口（如 `USB 10/100/1000 LAN`）；没有就是转接器驱动问题，换一个免驱的转接器（苹果官方 USB-C 转以太网或绿联等主流品牌一般免驱）。识别后在界面「认证网卡」里手动选一次。

**Q：第一次通知没弹出来？**
macOS 首次用 osascript 发通知时会弹权限提示，请在「系统设置 → 隐私与安全性 → 通知」里允许「JMU 夜间联网」。

**Q：认证时提示需要输入密码？**
核心以 root 运行，靠 `/etc/sudoers.d/jmu-network-unlock` 免密 sudo。如果提示输入密码，说明该文件没装好或被改动过，重新跑 `bash install.sh`（它会校验并修复），不要手动改 sudoers 文件。

**Q：核心启动失败，日志里有 `pcap_open_live` 报错？**
先确认：转接器已插好、网线已接、网口已在 `ifconfig` 里出现且状态为 `active`；再确认没有其他 802.1X 客户端占用（见第一条）。

**Q：开代理（Shadowrocket 等 VPN）后夜间认证老掉？**
旧版联网探测走系统 DNS，TUN 代理的 fake-ip 会让探测必然失败，调度器误判掉线、每 2 分钟杀掉认证核心重认证。现已修复：探测改用 DHCP 下发的校园 DNS 直查真实地址并绑定有线网口（不进 utun）；且核心在线时单次探测失败不再重认证，连续 3 轮（约 6 分钟）失败才认定掉线。仍掉线请附 `app/runtime.log` 反馈，并注明代理模式（TUN/系统代理）。

## 风险提示（必读）

- **同一宿舍仅限一人使用**，多人同时运行会互相冲突、互相顶掉。
- **夜间时段只能用教育网，且限速**，不要指望夜间跑满速。
- **借用办公区认证 IP 可能被学校检测到**，存在账号受限、断网甚至处分的风险；请只用**自己的账号**，后果自担。本项目不是学校或锐捷的官方客户端。
- 密码只存在本机 `app/config.txt`（权限 600），不要发给别人、不要上传到网盘或代码仓库。
- 核心二进制以 root 运行、sudoers 放行该单一路径加 `/bin/kill -TERM/-KILL`（kill 未限定 PID，理论上可免密结束任意进程，这是当前实现为停止 root 核心做的取舍）：**不要把该二进制换成别的程序**，也不要把 sudoers 文件改得更宽（如改成 `ALL`），否则等于给了免密 root。不接受这一取舍的请勿安装，或自行改造成只停核心的受限包装脚本后再用。
- 随机认证 IP 只是换一个候选地址，不等于已验证可用；多人集中用同一地址会互相干扰。

## 许可

- 界面与脚本（`macos/` 下的 Python / Shell / launchd 部分）：MIT，与仓库其余自有代码一致。
- 认证核心（含上游 jmuSupplicant 的 Apache-2.0 代码及 GPL-3.0-or-later 的第三方加密实现）：组合核心按 **GPL-3.0-or-later** 分发。
- 许可证全文与归属说明在仓库根目录的 `LICENSE`、`NOTICE.md`、`licenses/` 中，`install.sh` 会把它们复制到安装目录的 `许可/` 文件夹；**单独分发 `macos/` 目录时必须一并带上这些文件**，不要删除源码里的版权头。详见 `LICENSES-NOTE.md`。

## 验证状态

| 项目 | 状态 |
|---|---|
| Python 文件语法检查（`py_compile`） | ✅ 已在本机检查通过（仅检查本移植包新写的文件） |
| Shell 脚本语法检查（`bash -n`） | ✅ 已通过 |
| C 核心在 macOS 上编译 | ✅ 已验证——MacBook Pro（Apple Silicon，macOS 27.3）+ Xcode CLT 编译通过 |
| 一键安装（`install.sh` 全流程） | ✅ 已验证——同机安装完成，USB-C 网口 `en6` 识别且链路正常 |
| 真实校园网 802.1X 握手（普通/夜间） | ❌ 未确认——待在宿舍有线环境实测后回填 |
| 与代理软件共存 | ❌ 未确认——有报告称与 Shadowrocket 不能同时开，待验证 |
| launchd 模板加载 | ⚠️ 模板已随安装写入 `~/Library/LaunchAgents/`，自动任务实际触发未单独验证 |
| 仓库测试集（`tests/`） | ❌ 未在 macOS 上跑——移植说明里列了适用的测试与改法 |

详细移植记录见 `PORTING-NOTES.md`。
