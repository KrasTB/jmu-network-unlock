# -*- coding: utf-8 -*-
"""有界、进程安全的本地事件日志；账号密码不进日志。

macOS 版：用 fcntl.flock 做跨进程锁（上游 Windows 版用 msvcrt.locking），
其余与上游一致：JSON 行、当前文件与一份备份各限 512 KiB、写日志前先把
config.txt 前两项（账号密码）从所有字段值里替换成 [已隐藏]。
"""
import datetime
import fcntl
import json
import os
from pathlib import Path
import threading
import time

from package_runtime import data_dir

MAX_BYTES = 512 * 1024
_thread_lock = threading.RLock()
_private_keys = {'user', 'username', 'password', 'pwd', 'args', 'command', 'commandline', 'packet', 'challenge'}


def debug_enabled(base=None):
    try:
        folder = Path(base) if base is not None else data_dir()
        return (folder / 'debug_logging.flag').is_file()
    except OSError:
        return False


def set_debug_logging(enabled):
    path = data_dir() / 'debug_logging.flag'
    if enabled:
        path.touch()
    else:
        path.unlink(missing_ok=True)


def _trim_log(path):
    if path.exists() and path.stat().st_size > MAX_BYTES:
        with open(path, 'rb') as stream:
            stream.seek(-MAX_BYTES, os.SEEK_END)
            stream.readline()  # 丢掉半截 UTF-8/JSON 记录
            tail = stream.read()
        temporary = path.with_name(path.name + '.compact.tmp')
        temporary.write_bytes(tail)
        os.replace(temporary, path)


def _clean(value, secrets):
    if isinstance(value, dict):
        return {str(key): '[已隐藏]' if str(key).lower() in _private_keys else _clean(item, secrets)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(item, secrets) for item in value]
    if isinstance(value, str):
        for secret in sorted(secrets, key=len, reverse=True):
            if secret:
                value = value.replace(secret, '[已隐藏]')
        return value[:1500]
    return value


def event(component, action, *, level='INFO', base=None, **fields):
    folder = Path(base) if base is not None else data_dir()
    if level == 'DEBUG' and not debug_enabled(folder):
        return
    try:
        secrets = (folder / 'config.txt').read_text(encoding='utf-8-sig').split()[:2]
    except OSError:
        secrets = []
    record = _clean(dict(time=datetime.datetime.now().isoformat(timespec='milliseconds'), level=level,
                         pid=os.getpid(), thread=threading.current_thread().name,
                         component=component, event=action, **fields), secrets)
    raw = (json.dumps(record, ensure_ascii=False, default=str) + '\n').encode('utf-8')
    if len(raw) > MAX_BYTES:
        record = {key: record[key] for key in ('time', 'level', 'pid', 'component', 'event')}
        record.update(component=str(record['component'])[:64], event=str(record['event'])[:128],
                      details_omitted=True)
        raw = (json.dumps(record, ensure_ascii=False) + '\n').encode('utf-8')
        if len(raw) > MAX_BYTES:
            return
    try:
        with _thread_lock, open(folder / 'runtime-log.lock', 'a+b') as lock:
            try:
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                for _ in range(50):
                    time.sleep(0.01)
                    try:
                        fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                        break
                    except OSError:
                        continue
                else:
                    return
            try:
                path = folder / 'runtime.log'
                for name in ('runtime.log.2', 'runtime.log.3'):
                    (folder / name).unlink(missing_ok=True)
                _trim_log(path)
                _trim_log(folder / 'runtime.log.1')
                if path.exists() and path.stat().st_size + len(raw) > MAX_BYTES:
                    os.replace(path, folder / 'runtime.log.1')
                with open(path, 'ab') as stream:
                    stream.write(raw)
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
