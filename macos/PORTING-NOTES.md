# macOS 移植说明（给开发者 / 排障用）

上游：本仓库 Windows 版（C 核心 + Python tkinter 界面）。
本目录 `macos/` 只包含**新写的文件**；构建时从仓库根目录 `core/src` 取核心源码打补丁，不改动仓库原有文件。

## 移植策略

仓库根目录（`macos/` 的上一级，含 `core/src`）作为源码来源；独立分发时也支持原仓库在相邻目录，或用 `--src` 指定。
`build.sh` 在 MacBook 上执行以下步骤：

1. 把 `$SRC/core/src` 复制到临时 staging 目录（不碰原仓库）；
2. 用 `core/patch_core.py` 对 staging 里的 4 个文件做精确字符串替换（见下表）；
3. 把 `core/macos_nic.c`、`core/macos_compat.h` 拷进 staging；
4. 用系统 clang 编译全部 `.c`（含 `mentohust_encryption/`），`-I core/macos_compat`
  （内含 `sys/malloc.h` 垫片）+ `-include core/macos_compat.h`，链接系统 libpcap；
5. 输出 `jmusupplicant`（无 `.exe` 后缀）。

Python 层不依赖原仓库：`app/` 下是按 macOS 重写的完整应用（同名模块、相同配置文件格式
`config.txt` / `nic.txt` / `auth_state.json` / `switch_status.json` / `runtime.log`），
可直接与上游的配置互认。

## C 核心改动清单

| 文件 | 改动 | 原因 |
|---|---|---|
| `core/src/init.c` | `init_NIC_address` 的 `#else` 前插入 `#elif defined(__APPLE__)` 空分支（实现在 `macos_nic.c`） | POSIX 分支用的 `SIOCGIFHWADDR` / `SIOCGIFADDR` / `SIOCGIFNETMASK` ioctl 与 `ifr.ifr_hwaddr` 在 macOS 上不存在，无法编译 |
| `core/src/init.c` | `init_NIC_name` 的 POSIX 分支（`getifaddrs`）**不改** | macOS 有 `getifaddrs`/`getnameinfo`，该分支可直接编译。注意：无 IPv4 地址的网口不会出现在交互选择列表里，GUI 传 `--interface_card` 时不受影响 |
| `core/src/auth_status.c` | `#else (void)status;` 改为真正的 POSIX 实现（`getenv("JMU_AUTH_RESULT_FILE")` → 写 `.tmp` → `rename()` 原子替换）+ `#include <stdlib.h>` | 原 POSIX 分支是空操作，Python 层靠状态文件判断认证结果，在 macOS 上必须写文件 |
| `core/src/main.c` | `open(LOCK_FILE_PATH, O_CREAT \| O_RDWR)` 补第三个参数 `0600` | 带 `O_CREAT` 的 `open()` 缺少 mode 参数是未定义行为（全平台 bug，本次顺手修掉） |
| `core/src/main.c` | macOS 下用 `sa.sa_sigaction = &HandleSigalrm; sa.sa_flags = SA_SIGINFO;` | `HandleSigalrm` 是三参数函数，用 `sa_handler` 注册是类型不匹配的未定义行为；其余平台保持原样 |
| `core/src/eap_frames_operations.c` | macOS 下抓包句柄 `pcap_open_live(..., -1, ...)` 改为 `1000` | macOS libpcap（BPF）不接受负读超时，`-1` 会使 `pcap_open_live` 直接失败；`pcap_loop(-1)` 本身仍会一直阻塞，行为等价 |
| `core/src/eap_frames_operations.c` | `daemon(1, 0)` 不改 | macOS 仍提供 `daemon()`（已废弃），`build.sh` 用 `-Wno-deprecated-declarations` 压掉警告；GUI 正常以前台方式运行核心，不依赖它 |
| `core/src/functions.h`、`construct_eap_frames.h` | 不改源码，改用 `core/macos_compat/sys/malloc.h` 垫片 | 两文件在非 Linux 下 `#include <sys/malloc.h>`，macOS 用户态没有这个头（内核专用）；垫片转发到 `<stdlib.h>` + `<malloc/malloc.h>` |
| `core/src/mentohust_encryption/*` | 其余文件不改；`byte_order.h` 的小端检测分支加 `defined(__aarch64__) \|\| defined(__arm64__)` | 其余是纯标准 C（MD5、Ruijie V4、RIPEMD128、SHA1、Tiger、Whirlpool、Ampheck），macOS clang 可直接编译；但 `byte_order.h` 原有分支只认 x86 / `__arm__`（32 位 ARM），Apple Silicon 会在编译时报 `#error "Can't detect CPU architechture"`，Apple Silicon 是小端架构，加进小端分支即正确 |

新增文件：

- `core/macos_nic.c`：macOS 版 `init_NIC_address()`。
  MAC 用 `getifaddrs` + `AF_LINK`（`sockaddr_dl` + `LLADDR`）；IP / 掩码用 `AF_INET` 的
  `ifa_addr` / `ifa_netmask`；网关用 `sysctl(NET_RT_DUMP)` 查默认路由（尽力而为，查不到就
  保持原值）；`--ip` / `--mask` 用户指定值优先（与原版一致）。
- `core/macos_compat.h`：强制 `-include`，保证 `u_char` 等类型（`sys/types.h`）在每个
  编译单元都可见（mentohust 头文件与 pcap 回调签名依赖它）。
- `core/patch_core.py`：精确字符串替换脚本；锚点找不到时直接报错退出，不做模糊替换。

### 不需要 Npcap 的原因

Windows 版用 Npcap 是因为 Windows 没有系统 pcap；macOS 自带 libpcap（BPF），头文件随
Xcode Command Line Tools 提供，库在 `/usr/lib/libpcap.dylib`。构建链 `-lpcap -liconv`（iconv 在 libSystem 里，但新版 SDK 仍需显式 `-liconv` 才能解析符号，实测缺了会链接失败）。

### macOS 特有问题

1. **BPF 权限**：`/dev/bpf*` 默认仅 root 可读写。核心必须以 root 运行；本移植用
   sudoers 白名单（`install.sh` 写 `/etc/sudoers.d/jmu-network-unlock`，放行
   `<安装目录>/app/jmusupplicant *` 与 `/bin/kill -TERM/-KILL *`，后者用于停止 root 核心、未限定 PID，是已知取舍）+ `sudo -n` 启动。核心二进制本身设为 root 所有、
   0755，用户不可写——否则白名单等于免密 root 漏洞。核心更新请走 `install.sh` /
   `build.sh`，不要手动替换二进制。
2. **系统 802.1X 客户端争抢**：macOS 的 `eapolclient` 会在网口配有 802.1X 描述文件时
   自动接管认证，与本程序互相干扰。规避方法：不要给该有线网口配 802.1X；已配的在
   「系统设置 → 网络」里删除。预检命令：`pgrep -x eapolclient` 应无输出。
3. **USB 网口设备名**：macOS 上 USB 转网口一般是 `en5`/`en6`/`en7`……（`en0` 是 Wi-Fi，
   不要选错）。`ifconfig` / `networksetup -listallhardwareports` 可查看。
4. **网关**：原 POSIX 分支根本不填网关（保持 `-1`）；macOS 版尽力用 sysctl 补一个，
   失败也不影响认证（帧里该字段服务器不严格校验）。
5. **心跳**：`SIGALRM` + `pcap_breakloop` 机制与 Linux 上游一致；`KeepOnline()` 每 20 秒
   发一次心跳（`main.c` 的 `sleep(20)` 循环）+ `alarm(30)`。

## Python 层改动清单

| 模块 | Windows 做法 | macOS 做法 |
|---|---|---|
| `package_runtime.py` | Win32 互斥体（`CreateMutexW`）、`CommandLineToArgvW`、检测 `Npcap/wpcap.dll` | `fcntl.flock` 文件锁、 `shlex.split` 比对命令、`ctypes` 加载系统 `libpcap.dylib` 做可用性检查 |
| `runtime_log.py` | `msvcrt.locking` | `fcntl.flock`（其余逻辑、日志格式、512 KiB 上限不变） |
| `runtime_support.py` | `curl.exe` + `-o NUL`；PowerShell 查进程；`kernel32.GetTickCount64` 算开机时间；`taskkill` 杀进程；直接 `Popen` 核心 | 系统 `curl` + `-o /dev/null`；`ps -ax -o pid= -o command=` 解析进程与 `-n` 模式；`time.clock_gettime(CLOCK_MONOTONIC)` 算开机时间；`sudo -n kill`（核心以 root 运行）；`sudo -n` 启动核心；删掉 `.pending-core` 热更新路径（root 属主的二进制用户无法替换，更新走安装脚本） |
| `nic_manager.py` | `getnic.ps1`（`Get-NetAdapter`）+ `ctypes` 调 `wpcap.dll` 的 `pcap_findalldevs` | `networksetup -listallhardwareports` + `ifconfig` 解析（`media: ...baseT` 判定有线，排除 Wi-Fi/虚拟网口）；`ctypes` 调系统 `libpcap.dylib` 的 `pcap_findalldevs`；`device` 字段直接用 BSD 名（`en7`） |
| `control.py` | `curl.exe`、`os.startfile`、`Microsoft YaHei` / `Consolas`、`gbk` 解码、`NO_WINDOW` | 系统 `curl`、`open` 命令、`PingFang SC` / `Menlo`、UTF-8 解码；其余界面逻辑、按钮、文案不变 |
| `launcher.py` | 注册表自启动、schtasks 计划任务、`pythonw.exe`、`os.startfile` | launchd agent（`~/Library/LaunchAgents/com.jmu.networkunlock.*.plist`，`launchctl bootstrap/bootout` 管理）；`sys.executable`；`open` 命令 |
| `auto_switch.py` | `curl.exe`、PowerShell 助手 | 系统 `curl`；删掉未使用的 PowerShell 助手 |
| `startup_guard.py` | PowerShell 助手、`.exe` 路径 | 删掉 PowerShell 助手；其余逻辑不变 |
| `switch_notifications.py` | `notify.ps1`（WinForms 气球通知） | `osascript -e 'display notification …'`；首次使用会弹 macOS 通知权限，请允许 |
| `minimal_mode.py` | `GetAsyncKeyState` 检测 Shift | 环境变量 `JMU_FULL_UI=1` 或 `--full` 参数；其余逻辑不变 |
| `network_restore.py` | 不变（逻辑与平台无关） | 不变；回调由 `launcher.py` 传入 launchd 版 |
| `schedule.py` | 不变 | 按相同规则重写（周一至周四、周日 23:00，周五至周六 24:00 断网，06:00 恢复，提前 8 分钟，`holidays.txt` 为 2027 年表，与上游 PR #2 同步） |
| `office_ip_policy.py` | 不变 | 按相同规则重写（保留地址 `172.20.1.11`、随机池 `172.20.1/2/3/4/8` 段） |
| `selftest_macos.py` | —（上游 `portable_selftest.py` 依赖 Windows 专属断言） | 新写：无副作用自检（libpcap 可加载、二进制存在可执行、配置模板合法、时间规则单测、办公 IP 规则、文件锁互斥、命令比对），输出 JSON 报告 |

配置文件格式与上游完全一致（`config.txt` 五字段、`nic.txt`、`auth_state.json`、
`switch_status.json`、`runtime.log` JSON 行），可与 Windows 版配置互认。

## 在 MacBook 上验证

已在一台 MacBook Pro（Apple Silicon，macOS 27.3）上完成第 1、2、4 步：编译与安装跑通，USB-C 网口识别为 `en6` 且链路正常；期间修复的四个问题（SDK 内 `libpcap.tbd` 识别、链接缺 `-liconv`、`RT_ROUNDUP` 缺失、sudoers 未放行停核心的 `kill`）均已包含在本目录代码中。第 5 步真实握手（普通/夜间）与代理软件共存尚未确认，验证后请回填本节与 README 的验证状态表。

```bash
cd jmu-network-unlock/macos

# 1. 语法检查（不跑任何认证）
python3 -m py_compile app/*.py
bash -n install.sh uninstall.sh build.sh
plutil -lint launchd/*.plist

# 2. 构建核心（核心源码取自仓库根目录 ../core/src）
sh build.sh
ls -l build/jmusupplicant

# 3. 自检（不碰真实网络认证）
python3 app/selftest_macos.py --report /tmp/jmu-selftest.json
cat /tmp/jmu-selftest.json

# 4. 一键安装
bash install.sh

# 5. 真实握手测试：插好网线，在校园网下打开 JMU 夜间联网.app，
#    先在正常时段点「重新认证」验证运营商认证，再在夜间时段验证夜间方案。
#    观察 runtime.log 与界面状态。
```

## 上游测试集的适用情况

`tests/` 里与平台无关、可直接参考的有：`test_module_review.py`（模块结构）、
`test_random_office_ip.py`（办公 IP 规则）、`test_log_limits.py`（日志上限）、
`test_switch_confirmation.py`（切换确认）、`test_carrier_recovery.py`（运营商恢复）、
`test_network_restore.py`、`test_minimal_mode.py`。这些测试 import 的是 Windows 版模块
（含 `powershell` / `winreg` / `msvcrt` mock），**不能直接在 macOS 上跑**；
要复用需把其中 Windows 专属的 mock 换成 macOS 等价物（`ps` / `launchctl` /
`osascript`）。`test_nic_manager.py` 的网卡选择逻辑已按 macOS 重写，可对照
`nic_manager.select_adapter` 的行为手写用例。本移植包未复制这些测试文件。

## 已知限制

- 核心以 root 运行期间，`jmusupp.lock` 与 `.auth-result-*.txt` 为 root 属主，属正常现象。
- `.auth-result-*.txt` 每次认证产生一个新文件，上游不自动清理，久了可手动删旧文件。
- `daemon(1, 0)` 后台模式在 macOS 上仍可用但已废弃；GUI 默认以前台方式运行核心并由
  launchd 管理生命周期，不依赖它。
- 交互式选网卡（`init_NIC_name` 的 POSIX 分支）只列出已有 IPv4 地址的网口；认证前
  网口若尚未取得地址，请用 GUI 的「认证网卡」选择（它不依赖地址）。
