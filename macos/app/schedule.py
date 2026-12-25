# -*- coding: utf-8 -*-
"""校园网断网时间规则（macOS 版）。

规则（与上游一致）：
  * 周一至周四、周日 23:00，周五至周六 24:00 进入夜间时段，次日 06:00 恢复；
  * 进入夜间时段前 8 分钟开始准备切换；
  * 节假日当天及节假日前一晚不切换（见 holidays.txt）。
"""
import datetime
import os

from package_runtime import data_dir

BASE = str(data_dir())
HOLIDAY_FILE = os.path.join(BASE, "holidays.txt")
# 全天夜间认证开关：在 app 目录放一个 always_bypass.flag 文件（或设环境变量
# JMU_ALWAYS_BYPASS=1），所有时段都按夜间方案（办公区 IP + 教育网）认证，
# 不再切运营商、不再做早间恢复。删掉该文件即恢复按时段切换。
ALWAYS_BYPASS_FILE = os.path.join(BASE, "always_bypass.flag")


def always_bypass():
    """是否开启全天夜间认证（flag 文件存在或环境变量为 1）。"""
    if os.environ.get("JMU_ALWAYS_BYPASS") == "1":
        return True
    return os.path.exists(ALWAYS_BYPASS_FILE)
RECOVER_HOUR = 6
PREP_MINUTES = 8

# 周一至周四、周日断网 23:00，周五至周六断网 24:00（用 24 表示次日 00:00；
# 周日 23:00 为上游 PR #2 实测修正）。
_WEEKDAY_CUTOFF_HOUR = (23, 23, 23, 23, 24, 24, 23)


def load_holidays(path=HOLIDAY_FILE):
    """读节假日表：一行一个 YYYY-MM-DD，# 后为注释；读不到返回空集。"""
    dates = set()
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            for raw in f:
                value = raw.split("#", 1)[0].strip()
                if not value:
                    continue
                try:
                    dates.add(datetime.date.fromisoformat(value))
                except ValueError:
                    pass
    except OSError:
        pass
    return dates


def is_holiday(day, holidays=None):
    if holidays is None:
        holidays = load_holidays()
    return day in holidays


def cutoff(day):
    """给定日期的断网时刻；节假日当天或节假日前一晚返回 None。"""
    holidays = load_holidays()
    tomorrow = day + datetime.timedelta(days=1)
    if day in holidays or tomorrow in holidays:
        return None
    hour = _WEEKDAY_CUTOFF_HOUR[day.weekday()]
    return datetime.datetime.combine(day, datetime.time(0)) + datetime.timedelta(hours=hour)


def is_blackout(dt=None, ignore_always=False):
    """当前是否处于夜间限制时段。凌晨 0 点到 6 点算前一晚的延续。

    全天夜间认证开启时恒为 True（除非 ignore_always，用于真实时段判断，
    如夜间失败通知只在真的到了限制时段才发）。
    """
    if not ignore_always and always_bypass():
        return True
    dt = dt or datetime.datetime.now()
    if dt.date() in load_holidays():
        return False
    if dt.hour < RECOVER_HOUR:
        previous = cutoff(dt.date() - datetime.timedelta(days=1))
        return bool(previous and dt >= previous)
    boundary = cutoff(dt.date())
    return bool(boundary and dt >= boundary)


def should_prepare_bypass(dt=None):
    """是否处于断网前 8 分钟的准备窗口（节假日不准备；全天夜间时无需准备）。"""
    if always_bypass():
        return False
    dt = dt or datetime.datetime.now()
    boundary = cutoff(dt.date())
    if not boundary:
        return False
    delta = (boundary - dt).total_seconds()
    return 0 < delta <= PREP_MINUTES * 60


def should_run(dt=None):
    """自动切换任务本轮是否该干活：夜间/准备时段每 2 分钟一次，其余看恢复窗口。"""
    dt = dt or datetime.datetime.now()
    if always_bypass():
        return dt.minute % 2 == 0
    if should_prepare_bypass(dt) or is_blackout(dt):
        return dt.minute % 2 == 0
    return is_carrier_recovery_time(dt)


def is_carrier_recovery_time(dt=None):
    """白天恢复运营商的时间窗：06:00 后每半小时的头 2 分钟，且不在夜间/准备时段。

    全天夜间认证开启时永不恢复运营商。
    """
    if always_bypass():
        return False
    dt = dt or datetime.datetime.now()
    return (dt.hour >= RECOVER_HOUR and dt.minute % 30 < 2 and
            not is_blackout(dt) and not should_prepare_bypass(dt))
