# -*- coding: utf-8 -*-
"""夜间切换 + 白天最多 4 次恢复运营商尝试（macOS 版）。

白天非恢复窗口不碰现有连接；只有明确的恢复时间窗才动夜间连接。
"""
import argparse
import datetime
import os
import subprocess
import sys
import time

from package_runtime import data_dir
from runtime_log import event
from runtime_support import (read_config, probe_network, auth_mode, process_info,
                             stop_core, start_core, auth_state, wait_authentication,
                             server_confirmed, server_status, read_auth_state,
                             monitor_stability)
from nic_manager import resolve_nic, NicError
from switch_notifications import record_switch, notify_night_failure, read_switch_status
from schedule import is_blackout, should_prepare_bypass, should_run, is_carrier_recovery_time

BASE = str(data_dir())
CFG = os.path.join(BASE, "config.txt")
NIC = os.path.join(BASE, "nic.txt")
LOG = os.path.join(BASE, "auto_switch.log")

PROBE = "http://connect.rom.miui.com/generate_204"

SVC_NAMES = {"0": "教育网", "1": "联通", "2": "移动", "3": "电信"}
HOLD_SEC = 60          # 切完后静置多久再确认
PORT_WAIT = 30         # 等端口开放的上限


def log(msg):
    event("scheduler", "自动切换事件", detail=msg)


def read_conf():
    return read_config(CFG)


def read_nic():
    return resolve_nic(force=True)["device"]


def current_mode():
    return auth_mode()


def wired_ip():
    from nic_manager import wired_ip as shared_wired_ip
    return shared_wired_ip()


def kill_proc(wait=7):
    return stop_core(wait)


def start_proc(mode, conf, nic):
    selected = resolve_nic(force=True, preferred=nic)
    return start_core(mode, conf, selected["device"])


def link_up():
    from nic_manager import link_up as shared_link_up
    return shared_link_up()


def online(timeout=4, attempts=1):
    ip = wired_ip()
    return bool(ip) and probe_network(ip, timeout=timeout, component="scheduler")


def wait_online(max_sec=PORT_WAIT, step=4):
    state = read_auth_state()
    return wait_authentication(state.get("mode"), state.get("device"), max_sec, 1, component="scheduler")


def rollback_edu(conf, nic):
    """回退到教育网夜间模式。"""
    log("  [回] 回退教育网模式…")
    kill_proc()
    start_proc("bypass", conf, nic)
    ok, sec = wait_online(35)
    if ok:
        log("  [OK] 已回到教育网（%d 秒后恢复）" % sec)
    else:
        log("  [!!] 回退失败（%d 秒内没通）—— 需要人工处理" % sec)
    return ok


def switch_to(mode, conf, nic, *, stability=False):
    record_switch("PENDING", mode, "等待本次服务器回应与有线联网验证")
    kill_proc()
    start_proc(mode, conf, nic)
    ok, elapsed = wait_online(35)
    from network_restore import paused
    if paused():
        return False
    if ok and stability:
        ok = monitor_stability(mode, nic, HOLD_SEC, 2)
    auth_state(mode, nic, verified=ok)
    event("scheduler", "切换验证结果", mode=mode, verified=ok, elapsed=elapsed, server_status=server_status())
    if ok:
        record_switch("VERIFIED", mode, "本次认证的完整成功回应与有线联网均已确认", connected=True)
    else:
        record_switch("FAILED", mode, "未收到本次完整认证成功回应，或有线联网验证未通过", connected=online())
    return ok


def visit_carrier_portal(nic):
    """静默访问本地运营商入口；HTTP 通不等于认证成功，只作恢复前的探路。"""
    adapter = resolve_nic(preferred=nic)
    if adapter['device'].casefold() != nic.casefold() or not adapter.get('ip'):
        raise NicError('所选有线网卡已改变或没有地址，停止本次运营商恢复。')
    try:
        result = subprocess.run(['curl', '-sS', '--noproxy', '*', '--interface', adapter['ip'],
                                 '--connect-timeout', '2', '--max-time', '4', '-o', '/dev/null',
                                 '-w', '%{http_code}', 'http://10.8.2.2/'],
                                capture_output=True, timeout=5)
        code = result.stdout.decode('ascii', errors='replace').strip()
        reached = result.returncode == 0 and code.isdigit() and 200 <= int(code) < 400
        event('carrier', '静默访问运营商入口', http_status=code, curl_exit=result.returncode,
              reached=reached, authentication_verified=False)
        return reached
    except (OSError, subprocess.TimeoutExpired) as exc:
        event('carrier', '访问运营商入口未完成', level='WARNING', reason=type(exc).__name__)
        return False


def recover_carrier(now):
    day = now.date().isoformat()
    slot = now.replace(minute=(now.minute // 30) * 30, second=0, microsecond=0).isoformat(timespec='minutes')
    previous = read_switch_status()
    attempts = previous.get('carrier_recovery_attempts', 0) if previous.get('carrier_recovery_day') == day else 0
    attempts = attempts if isinstance(attempts, int) and attempts >= 0 else 0
    if (previous.get('carrier_recovered_day') == day or attempts >= 4 or
            previous.get('carrier_recovery_slot') == slot):
        event('carrier', '本轮不再尝试运营商恢复', level='DEBUG', attempts=attempts, day=day)
        return 0
    try:
        mode = current_mode()
        if mode == 'normal':
            event('carrier', '当前已使用运营商认证，保持原连接', level='DEBUG')
            return 0
        if mode != 'bypass' and read_auth_state().get('mode') != 'bypass':
            event('carrier', '没有需要恢复的夜间连接，保持现状', level='DEBUG')
            return 0
        # 先持久化本次尝试：任务重启也不能重复同一时间窗或重置每日上限。
        record_switch('PENDING', 'normal', '静默尝试恢复运营商，等待本次认证及联网验证',
                      carrier_recovery_day=day, carrier_recovery_attempts=attempts + 1,
                      carrier_recovery_slot=slot)
        conf = read_conf()
        nic = read_nic()
        visit_carrier_portal(nic)
        ok = switch_to('normal', conf, nic)
        from network_restore import paused
        if paused():
            return 0
        if ok:
            record_switch('VERIFIED', 'normal', '运营商认证与有线联网已确认，当天停止恢复尝试',
                          connected=True, carrier_recovered_day=day)
            return 0
        restored = switch_to('bypass', conf, nic)
        record_switch('FAILED', 'normal',
                      '运营商恢复未通过验证；已恢复夜间连接' if restored else '运营商恢复及夜间回退均未通过验证',
                      connected=restored, restored_mode='bypass' if restored else None)
        return 1
    except Exception as exc:
        from network_restore import paused
        if paused():
            return 0
        event('carrier', '本次运营商恢复未完成', level='WARNING', reason=str(exc))
        record_switch('FAILED', 'normal', '运营商恢复未完成：' + str(exc), connected=False)
        return 2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-hold", action="store_true")
    args = ap.parse_args()
    now = datetime.datetime.now()
    night = is_blackout(now)
    prepare = should_prepare_bypass(now)
    # 白天连接由已有会话或用户手动操作管理；历史失败绝不能重新打开自动恢复。
    if not night and not prepare:
        if is_carrier_recovery_time(now):
            return recover_carrier(now)
        event("scheduler", "正常时段不执行自动联网检测或认证", level='DEBUG')
        return 0
    previous_switch = read_switch_status()
    recovery_due = previous_switch.get("status") == "FAILED" and previous_switch.get("connected") is False
    if not args.force and not should_run(now) and not recovery_due:
        event("scheduler", "本轮无需切换", level='DEBUG', reason="不在检查窗口")
        return 0
    try:
        conf = read_conf()
        nic = read_nic()
        mode = current_mode()
        healthy = online()
        accepted_bypass = server_confirmed("bypass", nic)
        event("scheduler", "切换决策", level='DEBUG', current_mode=mode, night=night, prepare=prepare,
              online=healthy, bypass_server_confirmed=accepted_bypass, service=conf["svc"])
        if (night or prepare) and accepted_bypass and not args.force:
            # 防抖：认证核心还活着且服务器已确认成功时，单次联网探测失败
            # （开 VPN 时 fake-ip/utun 路由干扰、瞬时丢包）绝不杀核心重认证，
            # 否则每 2 分钟一轮调度就会把连接打掉一次。连续 3 轮探测都失败
            # （约 6 分钟）才认定真掉线并重认证；核心进程已退出则立即重认证。
            try:
                core_alive = any(r["mode"] == "bypass" for r in process_info())
            except RuntimeError:
                core_alive = False
            if core_alive:
                if healthy:
                    if previous_switch.get("probe_fail_streak"):
                        record_switch("VERIFIED", "bypass", "夜间认证已确认，有线当前可上网",
                                      connected=True, probe_fail_streak=0)
                    elif night:
                        record_switch("VERIFIED", "bypass", "夜间认证已确认，有线当前可上网",
                                      connected=True)
                    return 0
                streak = previous_switch.get("probe_fail_streak", 0)
                streak = streak if isinstance(streak, int) and streak >= 0 else 0
                last_fail = previous_switch.get("probe_fail_at", 0)
                if not isinstance(last_fail, (int, float)) or time.time() - last_fail >= 90:
                    streak += 1
                if streak < 3:
                    record_switch("VERIFIED", "bypass",
                                  "认证核心在线，联网探测失败第 %d 次，暂不重认证（防 VPN/探测误判）" % streak,
                                  connected=True, probe_fail_streak=streak,
                                  probe_fail_at=time.time())
                    return 0
                log("连续 %d 轮联网探测失败，认定掉线，重新认证" % streak)
                record_switch("PENDING", "bypass", "连续探测失败，重新认证",
                              probe_fail_streak=0)
        if night and not accepted_bypass:
            notify_night_failure(now=now, connected=healthy, reason="已到限制时段，提前夜间认证仍未确认")
        desired = "bypass"
        state = read_auth_state()
        age = max(0, time.time() - state.get("started", 0))
        same_attempt = state.get("mode") == desired and state.get("device") == nic
        # 只给一次真实、最近的尝试留短暂的完成时间；过期进程不再强制等 20 秒。
        if same_attempt and age < 20 and server_status(state) in ("PENDING", "STAGE1_OK", "RETRYING"):
            if wait_online(15)[0]:
                record_switch("VERIFIED", desired, "正在进行的认证已完成验证", connected=True)
                return 0
        if same_attempt and age < 90 and not args.force and not state.get("verified"):
            event("scheduler", "暂缓重复认证", level='DEBUG', reason="距离上次尝试不足90秒", age=round(age, 1))
            return 1
        ok = switch_to(desired, conf, nic)
        from network_restore import paused
        if paused():
            return 0
        if not ok:
            if prepare and mode == "normal" and not online():
                log("提前夜间认证失败且网络不可用，先恢复正常时段运营商连接")
                restored = switch_to("normal", conf, nic)
                record_switch("FAILED", "bypass",
                              "提前认证失败；已恢复运营商连接" if restored else "提前认证失败，恢复运营商也未通过验证",
                              connected=restored)
            if night:
                notify_night_failure(now=now, connected=online())
        return 0 if ok else 1
    except Exception as exc:
        from network_restore import paused
        if paused():
            return 0
        event("scheduler", "自动切换失败", level="ERROR", reason=str(exc), error_type=type(exc).__name__)
        record_switch("FAILED", "bypass" if night or prepare else "normal", str(exc), connected=False)
        if night:
            notify_night_failure(now=now, connected=False, reason=str(exc))
        return 2


if __name__ == "__main__":
    sys.exit(main())
