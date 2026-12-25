# -*- coding: utf-8 -*-
"""macOS 版：稳定的数据路径、跨进程互斥与 libpcap 可用性检查。

对应上游 Windows 版的 package_runtime.py：
  * Win32 互斥体 -> fcntl.flock 文件锁
  * CommandLineToArgvW 命令比对 -> shlex 词法切分后比对
  * Npcap 检测 -> 系统 libpcap 可加载性检查（不需要安装驱动）
"""
from contextlib import contextmanager
import ctypes
import hashlib
import os
from pathlib import Path
import shlex
import subprocess
import sys


def data_dir():
    """数据目录：app/ 所在目录（config.txt、日志、状态文件都在这里）。"""
    return Path(__file__).resolve().parent


def app_command(mode):
    """返回以后台模式运行本程序的命令行。"""
    if mode not in {'startup-guard', 'auto-switch'}:
        raise ValueError('Unknown application mode')
    return [sys.executable, str(data_dir() / 'launcher.py'), '--' + mode]


def command_matches(command, mode):
    """判断一条命令（字符串或 argv 列表）是否等于本程序的后台模式调用。"""
    if isinstance(command, str):
        try:
            values = shlex.split(command)
        except ValueError:
            return False
    elif isinstance(command, (list, tuple)):
        values = [str(v) for v in command]
    else:
        return False
    expected = app_command(mode)
    if len(values) != len(expected):
        return False
    # 可执行文件路径允许大小写/符号链接差异，其余参数必须完全一致。
    first_ok = os.path.realpath(values[0]) == os.path.realpath(expected[0])
    return first_ok and values[1:] == expected[1:]


@contextmanager
def instance_lock(kind):
    """跨进程互斥：对数据目录下的锁文件加非阻塞排他锁。

    让出 True 表示拿到锁；False 表示已有同类操作在运行。
    锁随文件描述符关闭自动释放，进程崩溃也不会死锁。
    """
    import fcntl
    name = 'jmu-' + kind + '-' + hashlib.sha256(
        str(data_dir()).encode('utf-8')).hexdigest()[:20] + '.lock'
    path = data_dir() / name
    lock_file = open(path, 'a+b')
    try:
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True
    finally:
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        lock_file.close()


def ensure_libpcap():
    """检查系统 libpcap 是否可用（可加载且能枚举网卡）。

    macOS 自带 libpcap，不需要安装 Npcap；枚举不需要 root 权限。
    返回 True/False，不抛异常。
    """
    try:
        lib = ctypes.CDLL('libpcap.dylib')
        lib.pcap_lib_version.restype = ctypes.c_char_p
        if not lib.pcap_lib_version():
            return False
        lib.pcap_findalldevs.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_char_p]
        lib.pcap_findalldevs.restype = ctypes.c_int
        head = ctypes.c_void_p()
        error = ctypes.create_string_buffer(256)
        if lib.pcap_findalldevs(ctypes.byref(head), error) != 0:
            return False
        lib.pcap_freealldevs.argtypes = [ctypes.c_void_p]
        lib.pcap_freealldevs(head)
        return True
    except OSError:
        return False


def check_eapolclient():
    """系统 802.1X 客户端是否在运行（会和本程序争抢认证）。

    eapolclient 只在网口配有 802.1X 描述文件时才会启动；返回 True 表示
    正在运行，需要用户去「系统设置 → 网络」删除该网口的 802.1X 配置。
    """
    try:
        result = subprocess.run(['pgrep', '-x', 'eapolclient'],
                                capture_output=True, timeout=5)
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False
