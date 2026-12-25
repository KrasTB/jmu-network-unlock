# -*- coding: utf-8 -*-
"""macOS 版：只用一块物理有线网卡做认证与联网检查。

对应上游 Windows 版的 nic_manager.py：
  * getnic.ps1（Get-NetAdapter）-> `networksetup -listallhardwareports` + `ifconfig`
  * wpcap.dll 的 pcap_findalldevs -> 系统 libpcap.dylib 的同名函数
  * NPF 设备路径（\\Device\\NPF_{GUID}）-> BSD 设备名（en5/en6/en7……）

有线判定：ifconfig 的 media 行含 baseT（如 1000baseT / 100baseTX），或端口名含
Ethernet/USB；Wi-Fi、蓝牙、Thunderbolt Bridge 与 utun/bridge 等虚拟口排除。
"""
import ctypes
import os
from pathlib import Path
import re
import subprocess
import threading
import time

from package_runtime import data_dir
from runtime_log import event


class NicError(RuntimeError):
    pass


_cache = None
_cache_at = 0.0
_cache_base = None
_lock = threading.RLock()

_VIRTUAL_PORT_HINTS = ('bluetooth', 'wi-fi', 'wifi', 'thunderbolt bridge', 'vpn',
                       'tunnel', 'loopback', 'awdl', 'llw', 'utun', 'bridge', 'stf',
                       'gif', 'p2p', 'ipsec')


def _run(args, timeout=10):
    result = subprocess.run(args, capture_output=True, timeout=timeout)
    if result.returncode:
        raise OSError('命令失败：' + ' '.join(args))
    return result.stdout.decode('utf-8', errors='replace')


def _hardware_ports():
    """解析 networksetup -listallhardwareports，返回 [{port, device, mac}]。"""
    text = _run(['networksetup', '-listallhardwareports'])
    ports = []
    current = {}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith('Hardware Port:'):
            if current:
                ports.append(current)
            current = {'port': line.split(':', 1)[1].strip()}
        elif line.startswith('Device:'):
            current['device'] = line.split(':', 1)[1].strip()
        elif line.startswith('Ethernet Address:'):
            current['mac'] = line.split(':', 1)[1].strip()
    if current:
        ports.append(current)
    return [p for p in ports if p.get('device')]


def _ifconfig(device):
    """解析 ifconfig <device>，返回 {status, ip, mac, media}。"""
    text = _run(['ifconfig', device])
    info = {'status': 'Down', 'ip': '', 'mac': '', 'media': ''}
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith('ether '):
            info['mac'] = stripped.split()[1]
        elif stripped.startswith('inet ') and not info['ip']:
            candidate = stripped.split()[1]
            if not candidate.startswith(('169.254.', '127.')):
                info['ip'] = candidate
        elif stripped.startswith('media:'):
            info['media'] = stripped
        elif stripped.startswith('status:'):
            info['status'] = 'Up' if stripped.split(':', 1)[1].strip() == 'active' else 'Down'
    return info


def _default_interface():
    """默认路由出口的 BSD 设备名（如 en7），查不到返回 ''。"""
    try:
        text = _run(['route', '-n', 'get', 'default'])
    except OSError:
        return ''
    match = re.search(r'^\s*interface:\s*(\S+)\s*$', text, re.MULTILINE)
    return match.group(1) if match else ''


def _supplicant_start():
    """认证进程在跑时返回启动时间 HH:MM:SS，否则返回 ''。"""
    try:
        pids = _run(['pgrep', '-x', 'jmusupplicant']).split()
        if not pids:
            return ''
        started = _run(['ps', '-o', 'lstart=', '-p', pids[0]]).strip()
        parts = started.split()
        return parts[3] if len(parts) >= 4 else '运行中'
    except OSError:
        return ''


def inventory(base=None):
    """枚举本机网卡；返回 {'adapters': [...], 'default_alias': 名称, 'supp': 启动时间}。"""
    base = Path(base) if base is not None else data_dir()
    try:
        ports = _hardware_ports()
        default_device = _default_interface()
        by_device = {p['device']: p['port'] for p in ports}
        adapters = []
        for port in ports:
            device = port['device']
            lowered = port['port'].lower()
            try:
                state = _ifconfig(device)
            except OSError:
                state = {'status': 'Down', 'ip': '', 'mac': '', 'media': ''}
            wireless = any(hint in lowered for hint in _VIRTUAL_PORT_HINTS)
            virtual = wireless or device.startswith(('bridge', 'stf', 'gif', 'utun', 'p2p', 'lo'))
            selectable = not wireless and not virtual
            media = state.get('media', '')
            wired = bool(selectable and (
                'baseT' in media or 'baseTX' in media or
                'ethernet' in lowered or 'usb' in lowered))
            adapters.append({
                'name': port['port'],
                'description': '%s；%s' % (port['port'], media or '未识别介质'),
                'status': state['status'],
                'wired': wired,
                'selectable': selectable,
                'device': device,
                'ip': state['ip'],
            })
        return {'adapters': adapters,
                'default_alias': by_device.get(default_device, ''),
                'supp': _supplicant_start()}
    except OSError as exc:
        raise NicError('读取网卡失败，请稍后重试；仍失败时查看系统网络服务。') from exc


def capture_devices():
    """只做枚举：用系统 libpcap 列出可抓包的设备名，不抓包、不改驱动。"""
    class PcapIf(ctypes.Structure):
        pass
    PcapIf._fields_ = [('next', ctypes.POINTER(PcapIf)), ('name', ctypes.c_char_p),
                       ('description', ctypes.c_char_p), ('addresses', ctypes.c_void_p),
                       ('flags', ctypes.c_uint)]
    try:
        lib = ctypes.CDLL('libpcap.dylib')
        lib.pcap_findalldevs.argtypes = [ctypes.POINTER(ctypes.POINTER(PcapIf)), ctypes.c_char_p]
        lib.pcap_findalldevs.restype = ctypes.c_int
        lib.pcap_freealldevs.argtypes = [ctypes.POINTER(PcapIf)]
        head = ctypes.POINTER(PcapIf)()
        error = ctypes.create_string_buffer(256)
        if lib.pcap_findalldevs(ctypes.byref(head), error) != 0:
            raise NicError('libpcap 无法枚举网卡，请检查 Xcode Command Line Tools 是否安装。')
        names = set()
        try:
            node = head
            while node:
                if node.contents.name:
                    names.add(node.contents.name.decode('ascii'))
                node = node.contents.next
        finally:
            lib.pcap_freealldevs(head)
        return names
    except OSError as exc:
        raise NicError('系统 libpcap 未就绪，请检查 Xcode Command Line Tools。') from exc


def select_adapter(adapters, preferred=''):
    candidates = [a for a in adapters if a.get('wired') is True and a.get('status') == 'Up']
    manual = [a for a in adapters if a.get('selectable', a.get('wired')) is True and a.get('status') == 'Up']
    for adapter in manual:
        if adapter['device'].casefold() == preferred.casefold():
            return adapter
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        raise NicError('多块有线网卡已连接，请在“设置 → 认证网卡”选择校园网对应的网卡。')
    if manual:
        raise NicError('检测到连接中的网卡，但未明确识别为有线类型。请在“设置 → 认证网卡”手动选择 USB 网卡。')
    if any(not a.get('wired') and a.get('status') == 'Up' for a in adapters):
        raise NicError('当前只有 Wi-Fi 等非有线连接可用。请接好校园网网线；本助手不能通过 Wi-Fi 完成此有线认证。')
    raise NicError('没有已连接的物理有线网卡，请插好网线；使用转接器时请确认已识别。')


def resolve_nic(*, base=None, force=False, preferred=None):
    global _cache, _cache_at, _cache_base
    base = Path(base) if base is not None else data_dir()
    with _lock:
        if not force and preferred is None and _cache is not None and _cache_base == base and time.monotonic() - _cache_at < 3:
            return dict(_cache)
        _cache = None
        info = inventory(base)
        explicit = preferred is not None
        if preferred is None:
            try:
                preferred = (base / 'nic.txt').read_text(encoding='utf-8-sig').strip()
            except OSError:
                preferred = ''
        devices = {s.casefold() for s in capture_devices()}
        for item in info['adapters']:
            event('nic', '网卡候选检查', level='DEBUG', base=base, interface=item['name'], device=item['device'],
                  status=item.get('status'), wired=item.get('wired'), selectable=item.get('selectable'),
                  visible_to_pcap=item['device'].casefold() in devices)
        visible = [a for a in info['adapters'] if a['device'].casefold() in devices]
        if not any(a.get('selectable', a.get('wired')) and a.get('status') == 'Up' for a in visible):
            # 保留“没有有线网卡”与“有网卡但 libpcap 不可见”的区分。
            select_adapter(info['adapters'], preferred)
            raise NicError('已识别有线网卡，但 libpcap 未提供该设备。请检查 Xcode Command Line Tools 与访问权限。')
        adapter = dict(select_adapter(visible, preferred))
        if explicit and adapter['device'].casefold() != preferred.casefold():
            raise NicError('所选网卡已断开，请刷新后重新选择。')
        path = base / 'nic.txt'
        if not path.exists() or path.read_text(encoding='utf-8-sig').strip() != adapter['device']:
            temp = path.with_suffix('.tmp')
            temp.write_text(adapter['device'] + '\n', encoding='ascii')
            os.replace(temp, path)
            event('nic', '已保存网卡选择', base=base, interface=adapter['name'], device=adapter['device'],
                  reason='手动指定' if explicit else '自动识别或恢复有效选择')
        event('nic', '认证网卡已确认', level='DEBUG', base=base, interface=adapter['name'], device=adapter['device'],
              source=adapter.get('ip'), route=info.get('default_alias'))
        adapter.update(default_alias=info.get('default_alias', ''), supp=info.get('supp', ''))
        _cache, _cache_at, _cache_base = adapter, time.monotonic(), base
        return dict(adapter)


def wired_ip():
    try:
        return resolve_nic().get('ip', '')
    except (NicError, OSError):
        return ''


def link_up():
    try:
        return resolve_nic()['status'] == 'Up'
    except (NicError, OSError):
        return False


def collect():
    try:
        adapter = resolve_nic()
        return {'STATUS': adapter['status'], 'IP': adapter.get('ip', ''),
                'IFACE': adapter.get('default_alias', ''), 'SUPP': adapter.get('supp', ''),
                'NIC_NAME': adapter['name']}
    except (NicError, OSError) as exc:
        return {'STATUS': 'Down', 'IP': '', 'IFACE': '', 'SUPP': '', 'NIC_ERROR': str(exc)}


def choose_dialog(parent, base=None):
    import tkinter as tk
    from tkinter import ttk
    import queue
    base = Path(base) if base is not None else data_dir()
    window = tk.Toplevel(parent)
    window.title('认证网卡')
    window.transient(parent)
    window.resizable(False, False)
    status = tk.StringVar(value='正在读取本机网卡…')
    ttk.Label(window, textvariable=status, wraplength=540).pack(padx=18, pady=12)
    picker = ttk.Combobox(window, state='readonly', width=72)
    picker.pack(padx=18, pady=8)
    entries = []
    events = queue.Queue()
    chosen = [False]

    def scan():
        save_button.config(state='disabled')
        refresh_button.config(state='disabled')
        status.set('正在对照系统与 libpcap 网卡列表…')

        def work():
            try:
                info = inventory(base)
                ready = [a for a in info['adapters'] if a.get('selectable', a.get('wired')) and a['status'] == 'Up']
                devices = {s.casefold() for s in capture_devices()}
                ready = [a for a in ready if a['device'].casefold() in devices]
                if not ready:
                    select_adapter(info['adapters'])
                    raise NicError('已连接有线网卡，但 libpcap 未提供该设备，请检查访问权限。')
                events.put((ready, '请选择连接校园网的有线网卡，保存后再点击重新认证。'))
            except Exception as exc:
                events.put(([], str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def poll():
        try:
            ready, message = events.get_nowait()
        except queue.Empty:
            window.after(100, poll)
            return
        if ready == 'saved':
            chosen[0] = True
            window.destroy()
            return
        entries[:] = ready
        picker['values'] = [a['name'] + ' — ' + a.get('description', '') + ' — ' + (a.get('ip') or '尚未取得 IPv4') for a in ready]
        if ready:
            picker.current(0)
        status.set(message)
        save_button.config(state='normal' if ready else 'disabled')
        refresh_button.config(state='normal')
        window.after(100, poll)

    def save():
        index = picker.current()
        if index < 0 or index >= len(entries):
            return
        # 保存前再查一次，打开对话框期间拔掉网卡就不能存。
        selected = entries[index]['device']
        save_button.config(state='disabled')
        refresh_button.config(state='disabled')

        def work():
            try:
                adapter = resolve_nic(base=base, force=True, preferred=selected)
                if adapter['device'].casefold() != selected.casefold():
                    raise NicError('所选网卡已断开，请刷新后重新选择。')
                events.put(('saved', ''))
            except Exception as exc:
                events.put(([], str(exc)))
        threading.Thread(target=work, daemon=True).start()

    buttons = ttk.Frame(window)
    buttons.pack(pady=14)
    refresh_button = ttk.Button(buttons, text='刷新', command=scan)
    refresh_button.pack(side='left', padx=8)
    save_button = ttk.Button(buttons, text='使用所选网卡', command=save)
    save_button.pack(side='left', padx=8)
    scan()
    window.after(100, poll)
    parent.wait_window(window)
    return chosen[0]
