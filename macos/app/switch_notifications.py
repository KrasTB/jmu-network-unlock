# -*- coding: utf-8 -*-
"""记录自动切换结果，并用 macOS 原生通知提醒（不抢焦点）。

macOS 版用 osascript 的 display notification（上游 Windows 版用 notify.ps1
的 WinForms 气球通知）。首次使用时 macOS 会弹通知权限，请在
「系统设置 → 隐私与安全性 → 通知」里允许「JMU 夜间联网」。
"""
import datetime
import json
from pathlib import Path
import subprocess

from package_runtime import data_dir
from runtime_log import event
from schedule import is_blackout, cutoff


def read_switch_status():
    try:
        value = json.loads((data_dir() / 'switch_status.json').read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(value):
    path = data_dir() / 'switch_status.json'
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    temp.replace(path)


def record_switch(status, mode, reason='', **fields):
    value = read_switch_status()
    incoming = dict(status=status, mode=mode, reason=reason, **fields)
    changed = any(value.get(key) != item for key, item in incoming.items())
    value.update(status=status, mode=mode, reason=reason,
                 updated=datetime.datetime.now().isoformat(timespec='seconds'), **fields)
    if status == 'VERIFIED':
        value['problem_active'] = False
    _save(value)
    event('switch', '自动切换状态', level='INFO' if changed else 'DEBUG',
          status=status, mode=mode, reason=reason, **fields)


def _osascript_notify(title, message):
    """发一条 macOS 通知；不等待、不阻塞。"""
    script = 'display notification %s with title %s' % (
        _applescript_string(message), _applescript_string(title))
    subprocess.Popen(['osascript', '-e', script],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


def _applescript_string(text):
    """把文本转成 AppleScript 字符串字面量（转义反斜杠与双引号）。"""
    escaped = str(text).replace('\\', '\\\\').replace('"', '\\"')
    return '"%s"' % escaped


def notify_night_failure(*, now=None, connected=False, reason='本次夜间认证尚未确认成功'):
    from network_restore import paused
    if paused():
        return False
    now = now or datetime.datetime.now()
    if not is_blackout(now, ignore_always=True):
        return False
    evening = now.date() - datetime.timedelta(days=1) if now.hour < 6 else now.date()
    boundary = cutoff(evening)
    if boundary is None:
        return False
    key = boundary.isoformat()
    previous = read_switch_status()
    if previous.get('problem_active') and previous.get('notice_boundary') == key:
        return False
    message = ('已到夜间限制时段，夜间认证未确认成功。' +
               ('当前连接仍可上网，但不能据此确认切换成功。' if connected else '当前有线联网验证未通过。') +
               '助手会按计划重试，可打开 JMU 夜间联网查看运行日志。')
    try:
        _osascript_notify('JMU 夜间联网：夜间认证未确认', message)
        previous.update(problem_active=True, notice_boundary=key, notification_requested=now.isoformat(),
                        status='FAILED', reason=reason)
        _save(previous)
        event('notification', '已请求 macOS 通知', boundary=key, connected=connected, reason=reason)
        return True
    except OSError as exc:
        event('notification', '无法请求系统通知', level='WARNING', error_type=type(exc).__name__)
        return False


def notify_result(title, message, *, warning=False):
    """发一条原生 macOS 通知，不弹窗。"""
    try:
        _osascript_notify(title, message)
        return True
    except OSError as exc:
        event('notification', '无法请求系统通知', level='WARNING', error_type=type(exc).__name__)
        return False
