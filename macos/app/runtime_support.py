# -*- coding: utf-8 -*-
"""macOS 版：配置校验、联网探测、认证进程管理与状态确认。

对应上游 Windows 版的 runtime_support.py：
  * curl.exe / -o NUL        -> 系统 curl / -o /dev/null
  * PowerShell 查进程        -> `ps -ax -o pid= -o command=` 解析
  * kernel32.GetTickCount64  -> time.clock_gettime(CLOCK_MONOTONIC)
  * taskkill                 -> sudo -n kill（核心以 root 运行）
  * 直接 Popen 核心          -> sudo -n 启动核心（sudoers 白名单只放行该二进制）
  * .pending-core 热更新     -> 删掉（root 属主的二进制用户无法替换，更新走安装脚本）

密码与上游一样放在命令行参数里（ps 对同用户/root 可见），与原设计保持一致。
"""
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import socket
import struct
import subprocess
import threading
import time
import uuid

from office_ip_policy import check_office_ip
from package_runtime import data_dir
from runtime_log import event

PROBES = ('http://connect.rom.miui.com/generate_204',
          'http://connectivitycheck.platform.hicloud.com/generate_204')
CORE_NAME = 'jmusupplicant'


def read_config(path):
    try:
        fields = Path(path).read_text(encoding='utf-8-sig').split()
    except OSError:
        event('config', '读取配置失败', level='ERROR')
        raise ValueError('无法读取账号配置，请打开设置重新保存。') from None
    if len(fields) != 5:
        raise ValueError('配置必须包含完整的五项，请打开设置重新保存。')
    user, password, address, mask, service = fields
    if not user or not password or '"' in user + password or user == '202500000000' or password == 'yourpassword':
        raise ValueError('账号配置无效，请填写自己的账号密码。')
    check_office_ip(address)
    ipaddress.IPv4Network('0.0.0.0/' + mask)
    if service not in ('0', '1', '2', '3'):
        raise ValueError('运营商设置无效，请重新选择。')
    event('config', '配置校验通过', level='DEBUG', office_ip=address, mask=mask, service=service)
    return dict(user=user, pwd=password, oip=address, omask=mask, svc=service)


def _dhcp_dns_servers(device):
    """从 DHCP 租约读校园网 DNS（ipconfig getoption），绕开系统解析器。

    开 Shadowrocket 等 TUN 代理时系统 DNS 会返回 fake-ip（198.18.x.x），
    拿它绑有线网卡探测必然失败，曾导致调度器误判掉线、每 2 分钟杀掉
    认证核心重认证。直接问 DHCP 下发的 DNS 拿真实地址可避开 fake-ip。
    """
    try:
        result = subprocess.run(['ipconfig', 'getoption', device, 'domain_name_server'],
                                capture_output=True, timeout=5)
        text = result.stdout.decode('ascii', errors='replace')
        return [s for s in text.split() if re.fullmatch(r'[0-9.]+', s)]
    except (OSError, subprocess.TimeoutExpired):
        return []


def _dns_a_query(host, server, src_ip=None, device=None, timeout=2.0):
    """最小 DNS A 查询：UDP 直连指定 DNS 服务器，返回 IPv4 列表（失败返回 []）。"""
    txid = struct.unpack('>H', os.urandom(2))[0]
    question = b''.join(bytes([len(part)]) + part.encode('ascii')
                         for part in host.split('.')) + b'\x00'
    packet = struct.pack('>HHHHHH', txid, 0x0100, 1, 0, 0, 0) + question + struct.pack('>HH', 1, 1)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.settimeout(timeout)
        if device:
            try:
                # IP_BOUND_IF(25)：把套接字绑到有线网口，查询不进 VPN 的 utun。
                sock.setsockopt(socket.IPPROTO_IP, 25,
                                struct.pack('I', socket.if_nametoindex(device)))
            except (OSError, AttributeError):
                pass
        if src_ip:
            sock.bind((src_ip, 0))
        sock.sendto(packet, (server, 53))
        data, _ = sock.recvfrom(2048)
    except OSError:
        return []
    finally:
        sock.close()
    try:
        rid, flags, qd, an = struct.unpack('>HHHH', data[:8])
        if rid != txid or not flags & 0x8000 or an == 0:
            return []
        offset = 12
        for _ in range(qd):
            while data[offset]:
                offset += data[offset] + 1
            offset += 5  # 根标签 0 + qtype + qclass
        ips = []
        for _ in range(an):
            if data[offset] & 0xC0 == 0xC0:
                offset += 2
            else:
                while data[offset]:
                    offset += data[offset] + 1
                offset += 1
            rtype, _rclass, _ttl, rdlen = struct.unpack('>HHIH', data[offset:offset + 10])
            offset += 10
            if rtype == 1 and rdlen == 4:
                ips.append(socket.inet_ntoa(data[offset:offset + 4]))
            offset += rdlen
        return ips
    except (struct.error, IndexError):
        return []


def _curl_probe(url, interface, resolve_ip, per_probe, component, started):
    args = ['curl', '-sS', '--noproxy', '*', '--connect-timeout', str(min(2, per_probe)),
            '--max-time', str(per_probe), '-o', '/dev/null', '-w', '%{http_code}']
    if interface:
        # 传网口名（en6）而非源 IP：libcurl 在 macOS 上据此绑接口（IP_BOUND_IF），
        # 流量强制走有线，不被 VPN 的默认路由吸进 utun。
        args += ['--interface', interface]
    if resolve_ip:
        host = url.split('/')[2]
        args += ['--resolve', '%s:80:%s' % (host, resolve_ip)]
    try:
        result = subprocess.run(args + [url], capture_output=True,
                                timeout=per_probe + 0.2)
        code = result.stdout.decode('ascii', errors='replace').strip()
        ok = result.returncode == 0 and code == '204'
        event(component, '联网检测', level='DEBUG', source=interface or '系统默认出口', url=url,
              curl_exit=result.returncode, http_status=code, online=ok,
              elapsed=round(time.monotonic() - started, 3))
        return ok
    except (OSError, subprocess.TimeoutExpired) as exc:
        event(component, '联网检测失败', level='WARNING', source=interface or '系统默认出口',
              url=url, reason=type(exc).__name__, elapsed=round(time.monotonic() - started, 3))
        return False


def probe_network(src_ip=None, *, device=None, timeout=6, component='network'):
    """有线联网探测，抗 VPN 干扰：真实 DNS + 绑网口，避开 fake-ip 与 utun 路由。"""
    started = time.monotonic()
    deadline = started + max(0, timeout)
    if src_ip and not device:
        try:
            from nic_manager import resolve_nic
            adapter = resolve_nic()
            if adapter.get('ip') == src_ip:
                device = adapter['device']
        except Exception:
            pass
    dns_servers = _dhcp_dns_servers(device) if device else []
    for url in PROBES:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        per_probe = min(3.0, remaining)
        host = url.split('/')[2]
        real_ips = []
        for server in dns_servers:
            real_ips = _dns_a_query(host, server, src_ip=src_ip, device=device,
                                    timeout=min(1.5, per_probe))
            if real_ips:
                break
        if real_ips:
            if _curl_probe(url, device, real_ips[0], per_probe, component, started):
                return True
            continue
        # 拿不到真实地址（无 DHCP DNS 或未认证时 DNS 不通）：退回系统解析，
        # 但仍绑网口名强制走有线。
        if _curl_probe(url, device or src_ip, None, per_probe, component, started):
            return True
    return False


def wait_check(probe, timeout=40, interval=2, *, component='authentication'):
    # interval=0 保留原有的“离线、按次数尝试”调用方式。
    if interval == 0:
        for attempt in range(1, max(1, int(timeout)) + 1):
            if probe():
                return True, attempt
        return False, timeout
    started = time.monotonic()
    deadline = started + max(0, timeout)
    attempts = 0
    while time.monotonic() < deadline:
        attempts += 1
        if probe():
            elapsed = math.ceil(time.monotonic() - started)
            event(component, '联网验证完成', verified=True, attempts=attempts, elapsed=elapsed)
            return True, elapsed
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(interval, remaining))
    elapsed = math.ceil(time.monotonic() - started)
    event(component, '联网验证超时', level='WARNING', verified=False, attempts=attempts,
          elapsed=elapsed, requested_timeout=timeout)
    return False, elapsed


def _sudo(*args, timeout=12):
    """以免密 sudo 跑一条命令；sudoers 未配好时抛错并提示重跑安装脚本。"""
    try:
        result = subprocess.run(['sudo', '-n'] + list(args),
                                capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError('无法执行提权命令，请重跑 install.sh 配置免密 sudo：' + str(exc)) from None
    if result.returncode:
        detail = (result.stderr or b'').decode('utf-8', errors='replace').strip()
        if 'password' in detail.lower() or 'a password is required' in detail:
            raise RuntimeError('免密 sudo 未生效（/etc/sudoers.d/jmu-network-unlock），请重跑 install.sh。')
        raise RuntimeError('提权命令失败：' + detail)
    return result


def process_info(*, all_copies=False):
    """列出本目录认证核心的进程：[{pid, mode}]，mode 由命令行有无 -n 判定。

    查不到进程时抛错（fail-closed：无法确认就不另起一个，避免重复认证）。
    """
    exe = str(data_dir() / CORE_NAME)
    try:
        result = subprocess.run(['ps', '-ax', '-o', 'pid=', '-o', 'command='],
                                capture_output=True, timeout=12)
        if result.returncode:
            raise OSError('ps failed')
    except (OSError, subprocess.TimeoutExpired) as exc:
        event('process', '认证进程检查失败', level='WARNING', reason=type(exc).__name__)
        raise RuntimeError('无法确认本程序的认证进程，请检查系统进程查询权限。') from None
    records = []
    for line in result.stdout.decode('utf-8', errors='replace').splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) != 2:
            continue
        pid, command = parts
        if not pid.isdigit():
            continue
        # 命令行第一项必须是本目录的核心二进制（同名系统进程不算）。
        argv0 = command.split(None, 1)[0]
        if os.path.realpath(argv0) != os.path.realpath(exe):
            continue
        mode = 'bypass' if re.search(r'(^|\s)-n(\s|$)', command) else 'normal'
        records.append({'pid': int(pid), 'mode': mode})
    return records


def auth_mode():
    records = process_info()
    if records:
        return records[0]['mode']
    state = read_auth_state()
    if state.get('verified') and server_confirmed(state.get('mode'), state.get('device')):
        try:
            device = (data_dir() / 'nic.txt').read_text(encoding='utf-8-sig').strip()
            if device.casefold() == state.get('device', '').casefold():
                return state.get('mode')
        except OSError:
            pass
    return None


def boot_epoch():
    """系统启动时刻（Unix 时间戳），用于判断认证状态文件是否属于本次开机。"""
    return int(time.time() - time.clock_gettime(time.CLOCK_MONOTONIC))


def read_auth_state():
    try:
        state = json.loads((data_dir() / 'auth_state.json').read_text(encoding='utf-8'))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def auth_state(mode, device=None, *, verified=False):
    previous = read_auth_state()
    device = device or previous.get('device', '')
    accepted = server_confirmed(mode, device)
    state = dict(previous) if previous.get('mode') == mode and previous.get('device') == device else {}
    state.update(mode=mode, device=device, verified=bool(verified and accepted),
                 boot=boot_epoch(), time=time.time())
    if verified and not accepted:
        event('authentication', '未将旧连接误认为本次认证成功', mode=mode, server_confirmed=False)
    _save_auth_state(state)
    return bool(state['verified'])


def _save_auth_state(state):
    try:
        temp = data_dir() / 'auth_state.tmp'
        temp.write_text(json.dumps(state), encoding='utf-8')
        os.replace(temp, data_dir() / 'auth_state.json')
    except OSError as exc:
        event('authentication', '保存认证状态失败', level='WARNING', reason=type(exc).__name__)


def begin_auth_attempt(mode, device):
    identifier = uuid.uuid4().hex
    state = dict(mode=mode, device=device, verified=False, boot=boot_epoch(), time=time.time(),
                 started=time.time(), attempt=identifier, result_file='.auth-result-' + identifier + '.txt')
    _save_auth_state(state)
    return state


def server_status(state=None):
    state = state if state is not None else read_auth_state()
    identifier = state.get('attempt', '')
    if not re.fullmatch('[0-9a-f]{32}', identifier):
        return 'UNKNOWN'
    name = '.auth-result-' + identifier + '.txt'
    if state.get('result_file') != name or abs(state.get('boot', 0) - boot_epoch()) >= 5:
        return 'UNKNOWN'
    try:
        value = (data_dir() / name).read_text(encoding='ascii').strip()
        return value if value in {'SUCCESS', 'STAGE1_OK', 'RETRYING', 'FAILURE'} else 'PENDING'
    except (OSError, UnicodeError):
        return 'PENDING'


def server_confirmed(mode, device=None):
    state = read_auth_state()
    return bool(mode and state.get('mode') == mode and
                (device is None or str(state.get('device', '')).casefold() == str(device).casefold()) and
                server_status(state) == 'SUCCESS')


def probe_device(device, *, timeout=4, component='authentication'):
    from nic_manager import resolve_nic, NicError
    try:
        adapter = resolve_nic()
    except (NicError, OSError):
        return False
    if adapter['device'].casefold() != device.casefold() or not adapter.get('ip'):
        event(component, '所选网卡已改变或没有地址', level='WARNING', expected_device=device)
        return False
    return probe_network(adapter['ip'], device=device, timeout=timeout, component=component)


def wait_authentication(mode, device=None, timeout=35, interval=1, *, component='authentication'):
    state = read_auth_state()
    device = device or state.get('device', '')
    attempt = state.get('attempt')
    started = time.monotonic()
    deadline = started + timeout
    while time.monotonic() < deadline:
        from network_restore import paused
        if paused():
            event(component, '认证验证已取消', reason='用户停止并恢复默认网络')
            return False, math.ceil(time.monotonic() - started)
        current = read_auth_state()
        if not attempt or current.get('attempt') != attempt:
            event(component, '认证任务已更换，停止验证旧任务', level='WARNING')
            return False, math.ceil(time.monotonic() - started)
        status = server_status(current)
        if status == 'FAILURE':
            break
        if server_confirmed(mode, device) and probe_device(device, timeout=min(4, max(0.1, deadline - time.monotonic())), component=component):
            auth_state(mode, device, verified=True)
            elapsed = math.ceil(time.monotonic() - started)
            event(component, '本次认证与有线联网均已确认', mode=mode, elapsed=elapsed)
            return True, elapsed
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(interval, remaining))
    elapsed = math.ceil(time.monotonic() - started)
    event(component, '本次认证未确认成功', level='WARNING', mode=mode, server_status=server_status(), elapsed=elapsed)
    auth_state(mode, device, verified=False)
    return False, elapsed


def monitor_stability(mode, device, seconds=60, interval=2):
    started = time.monotonic()
    while True:
        if not server_confirmed(mode, device) or not probe_device(device, component='stability'):
            auth_state(mode, device, verified=False)
            event('stability', '连接在稳定性检查中失效，立即回退', elapsed=round(time.monotonic() - started, 2))
            return False
        remaining = seconds - (time.monotonic() - started)
        if remaining <= 0:
            return True
        time.sleep(min(interval, remaining))


def stop_core(wait=7, *, all_copies=False):
    """停掉本目录的认证进程（核心以 root 运行，用 sudo kill）。"""
    records = process_info(all_copies=True) if all_copies else process_info()
    for record in records:
        _sudo('kill', '-TERM', str(int(record['pid'])))
        event('authentication', '停止本目录认证进程', pid_target=record['pid'])
    if records and wait:
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            try:
                if not process_info():
                    return
            except RuntimeError:
                return
            time.sleep(0.5)
        for record in records:
            try:
                _sudo('kill', '-KILL', str(int(record['pid'])))
            except RuntimeError:
                pass


def start_core(mode, conf, nic):
    from network_restore import paused
    if paused():
        raise RuntimeError('本项目认证已暂停，请手动点击“重新认证”后再试。')
    exe = str(data_dir() / CORE_NAME)
    if not os.path.isfile(exe) or not os.access(exe, os.X_OK):
        raise RuntimeError('认证核心不存在或不可执行，请重跑 install.sh：' + exe)
    args = ['sudo', '-n', exe, '-u', conf['user'], '-p', conf['pwd'],
            '-s', '0' if mode == 'bypass' else conf['svc'],
            '--interface_card', nic]
    if mode == 'bypass':
        args += ['-n', '--ip', conf['oip'], '--mask', conf['omask']]
    environment = os.environ.copy()
    environment['JMU_MIDNIGHT_SERVICE'] = conf['svc']
    started = time.monotonic()
    attempt = begin_auth_attempt(mode, nic)
    environment['JMU_AUTH_RESULT_FILE'] = str(data_dir() / attempt['result_file'])
    event('authentication', '启动认证', mode=mode, service=conf['svc'], device=nic,
          office_ip=conf['oip'] if mode == 'bypass' else None)
    try:
        if paused():
            raise RuntimeError('认证已被“停止并恢复默认网络”取消。')
        proc = subprocess.Popen(args, cwd=str(data_dir()), env=environment,
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
    except OSError as exc:
        event('authentication', '启动认证失败', level='ERROR', reason=type(exc).__name__)
        raise RuntimeError('认证程序未能启动，请检查程序文件与免密 sudo 配置。') from None
    event('authentication', '认证进程已启动', pid_target=proc.pid, mode=mode)
    if paused():
        try:
            _sudo('kill', '-KILL', str(proc.pid))
        except RuntimeError:
            pass
        raise RuntimeError('认证已被“停止并恢复默认网络”取消。')

    def monitor():
        code = proc.wait()
        event('authentication', '认证进程退出', level='INFO' if code == 0 else 'WARNING',
              pid_target=proc.pid, exit_code=code, mode=mode,
              elapsed=round(time.monotonic() - started, 3))
    threading.Thread(target=monitor, name='auth-exit-monitor', daemon=True).start()
    return proc


def manual_auth(app, mode, service=None):
    from nic_manager import resolve_nic
    if not app.auth_lock.acquire(blocking=False):
        app.root.after(0, lambda: app.tip.config(text='已有认证操作进行中，请稍候'))
        event('manual', '认证被跳过', reason='已有认证操作')
        return
    started = time.monotonic()
    app._auth_phase = '检查配置和网卡'
    try:
        from network_restore import resume
        resume()
        conf = read_config(data_dir() / 'config.txt')
        if service is not None:
            conf['svc'] = service
        adapter = resolve_nic(force=True)
        event('manual', '手动认证开始', mode=mode, device=adapter['device'], interface=adapter['name'])
        app._auth_phase = '释放旧认证进程'
        stop_core()
        app._auth_phase = '启动认证并验证联网'
        start_core(mode, conf, adapter['device'])
        ok, elapsed = wait_authentication(mode, adapter['device'], timeout=40, component='manual')
        auth_state(mode, adapter['device'], verified=ok)
        text = ('认证成功，有线网络已验证可用（%d 秒）' if ok else
                '未确认认证成功：服务器回应或有线联网验证未通过（%d 秒），请查看日志') % elapsed
        app.root.after(0, lambda text=text: app.tip.config(text=text))
        event('manual', '手动认证结束', verified=ok, mode=mode,
              total_elapsed=round(time.monotonic() - started, 3))
    except Exception as exc:
        text = '认证未完成：' + str(exc)
        event('manual', '手动认证异常', level='ERROR', reason=str(exc), error_type=type(exc).__name__)
        app.root.after(0, lambda text=text: app.tip.config(text=text))
    finally:
        app._auth_phase = ''
        app.auth_lock.release()
