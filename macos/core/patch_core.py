#!/usr/bin/env python3
"""把 macOS 补丁应用到 staging 目录里的核心源码（原仓库不动）。

用法：python3 patch_core.py <staging/src>
每个替换都是按行精确匹配（行尾空白不敏感）；锚点找不到或出现多次时直接
报错退出，不做模糊替换。补丁共 5 处：init.c、auth_status.c、main.c、
eap_frames_operations.c、mentohust_encryption/byte_order.h（Apple Silicon）。
"""
import sys
from pathlib import Path


def replace(path, old, new, label):
    """按行精确替换（行尾空白不敏感）；锚点必须恰好出现一次。"""
    text = path.read_text(encoding="utf-8")
    old_lines = old.splitlines()
    lines = text.splitlines(keepends=True)
    hits = [i for i in range(len(lines) - len(old_lines) + 1)
            if all(lines[i + j].rstrip() == old_lines[j].rstrip() for j in range(len(old_lines)))]
    if len(hits) != 1:
        raise SystemExit(
            "补丁失败：%s 中锚点 [%s] 出现 %d 次（应为 1 次），请检查原仓库版本是否变化，"
            "并对照 PORTING-NOTES.md 手动修改。" % (path, label, len(hits))
        )
    i = hits[0]
    new_lines = [(line + "\n") for line in new.splitlines()]
    path.write_text("".join(lines[:i] + new_lines + lines[i + len(old_lines):]), encoding="utf-8")
    print("已打补丁：%s [%s]" % (path.name, label))


def main():
    if len(sys.argv) != 2:
        raise SystemExit("用法：patch_core.py <staging/src>")
    src = Path(sys.argv[1])

    # ---- 1. init.c：macOS 版 init_NIC_address 由 macos_nic.c 提供 ----
    # POSIX 分支用的 SIOCGIFHWADDR / SIOCGIFADDR / SIOCGIFNETMASK 与 ifr.ifr_hwaddr
    # 在 macOS 上不存在，无法编译；只把地址读取函数交给 macOS 实现，
    # init_NIC_name 的 POSIX 分支（getifaddrs）在 macOS 上可直接编译，不动。
    replace(
        src / "init.c",
        "  free(addrs);\n  return 0;\n}\n#else\nint init_NIC_address(NIC_STRUCT *nic_info)",
        "  free(addrs);\n  return 0;\n}\n"
        "#elif defined(__APPLE__)\n"
        "/* macOS implementation lives in macos_nic.c (getifaddrs AF_LINK/AF_INET). */\n"
        "#else\nint init_NIC_address(NIC_STRUCT *nic_info)",
        "init.c: macOS 跳过 POSIX 版 init_NIC_address",
    )

    # ---- 2. auth_status.c：POSIX 分支写真实的状态文件 ----
    replace(
        src / "auth_status.c",
        '#include "auth_status.h"\n#include <stdio.h>\n#include <string.h>',
        '#include "auth_status.h"\n#include <stdio.h>\n#include <stdlib.h>\n#include <string.h>',
        "auth_status.c: 补 stdlib.h（getenv）",
    )
    replace(
        src / "auth_status.c",
        "#else\n    (void)status;\n#endif",
        "#else\n"
        "    /* POSIX (macOS/Linux): write the status token to the file the UI layer\n"
        "       polls, via tmp + rename so readers never see a partial write. */\n"
        "    const char *path;\n"
        "    char tmp[4096];\n"
        "    FILE *stream;\n"
        "    if (strcmp(status, \"SUCCESS\") && strcmp(status, \"STAGE1_OK\") &&\n"
        "        strcmp(status, \"RETRYING\") && strcmp(status, \"FAILURE\")) return;\n"
        "    path = getenv(\"JMU_AUTH_RESULT_FILE\");\n"
        "    if (!path || !*path || strlen(path) >= sizeof(tmp) - 5) return;\n"
        "    snprintf(tmp, sizeof(tmp), \"%s.tmp\", path);\n"
        "    stream = fopen(tmp, \"wb\");\n"
        "    if (!stream) return;\n"
        "    fputs(status, stream);\n"
        "    fputs(\"\\n\", stream);\n"
        "    if (fclose(stream) != 0) { remove(tmp); return; }\n"
        "    rename(tmp, path);\n"
        "#endif",
        "auth_status.c: POSIX 分支写状态文件",
    )

    # ---- 3. main.c：open() 补 mode 参数；macOS 下用 sa_sigaction ----
    replace(
        src / "main.c",
        "  fd = open(LOCK_FILE_PATH, O_CREAT | O_RDWR);",
        "  fd = open(LOCK_FILE_PATH, O_CREAT | O_RDWR, 0600);",
        "main.c: open() 补 mode 参数",
    )
    replace(
        src / "main.c",
        "  memset(&sa, 0, sizeof(sa));\n"
        "  sa.sa_handler = &HandleSigalrm;\n"
        "  sigfillset(&sa.sa_mask);",
        "  memset(&sa, 0, sizeof(sa));\n"
        "#if defined(__APPLE__)\n"
        "  /* HandleSigalrm() takes (int, siginfo_t *, void *): register it as\n"
        "     sa_sigaction with SA_SIGINFO instead of sa_handler. */\n"
        "  sa.sa_sigaction = &HandleSigalrm;\n"
        "  sa.sa_flags = SA_SIGINFO;\n"
        "#else\n"
        "  sa.sa_handler = &HandleSigalrm;\n"
        "#endif\n"
        "  sigfillset(&sa.sa_mask);",
        "main.c: macOS 用 sa_sigaction 注册信号处理",
    )

    # ---- 4. eap_frames_operations.c：macOS libpcap 不接受负读超时 ----
    replace(
        src / "eap_frames_operations.c",
        "  descr = pcap_open_live(nic_info.nic_name, SNAP_LENGTH, 0, -1,  pcap_errbuf);",
        "#if defined(__APPLE__)\n"
        "  /* macOS libpcap (BPF) rejects a negative read timeout; 1000 ms keeps\n"
        "     pcap_loop() blocking overall while waking periodically. */\n"
        "  descr = pcap_open_live(nic_info.nic_name, SNAP_LENGTH, 0, 1000, pcap_errbuf);\n"
        "#else\n"
        "  descr = pcap_open_live(nic_info.nic_name, SNAP_LENGTH, 0, -1,  pcap_errbuf);\n"
        "#endif",
        "eap_frames_operations.c: macOS 抓包超时 -1 改为 1000ms",
    )

    # ---- 5. byte_order.h：Apple Silicon 不在原有小端检测分支里 ----
    # 原有分支只认 x86 / __arm__（32 位 ARM）等；Apple Silicon 用 __aarch64__ /
    # __arm64__，不加会在编译时报 #error "Can't detect CPU architechture"。
    # Apple Silicon 是小端架构，加进小端分支即正确。
    replace(
        src / "mentohust_encryption/byte_order.h",
        "#if (defined(__BYTE_ORDER) && defined(__LITTLE_ENDIAN) && \\\n"
        "\t\t__BYTE_ORDER == __LITTLE_ENDIAN) || \\\n"
        "\tdefined(CPU_IA32) || defined(CPU_X64) || \\\n"
        "\tdefined(__ia64) || defined(__ia64__) || defined(__alpha__) || defined(_M_ALPHA) || \\\n"
        "\tdefined(vax) || defined(MIPSEL) || defined(_ARM_) || defined(__arm__)",
        "#if (defined(__BYTE_ORDER) && defined(__LITTLE_ENDIAN) && \\\n"
        "\t\t__BYTE_ORDER == __LITTLE_ENDIAN) || \\\n"
        "\tdefined(CPU_IA32) || defined(CPU_X64) || \\\n"
        "\tdefined(__ia64) || defined(__ia64__) || defined(__alpha__) || defined(_M_ALPHA) || \\\n"
        "\tdefined(vax) || defined(MIPSEL) || defined(_ARM_) || defined(__arm__) || \\\n"
        "\tdefined(__aarch64__) || defined(__arm64__) /* Apple Silicon, little-endian */",
        "byte_order.h: Apple Silicon 进小端分支",
    )

    print("全部补丁应用成功。")


if __name__ == "__main__":
    main()
