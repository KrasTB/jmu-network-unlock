# -*- coding: utf-8 -*-
"""macOS 版唯一入口。

启动方式：
  * 双击「JMU 夜间联网.app」或 python3 launcher.py：打开主界面（最简模式除外）
  * --startup-guard：登录后自动认证一次（launchd 启动代理调用）
  * --auto-switch：定时切换（launchd 每 2 分钟调用）
  * --minimal：只做一次认证；--full：强制完整界面
  * --self-test <报告路径>：无副作用自检

对应上游 Windows 版的改动：注册表自启动与 schtasks 计划任务改为 launchd；
Npcap 检测改为系统 libpcap 检查；os.startfile 改为 open 命令。
"""
import ipaddress
import os
from pathlib import Path
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox, ttk

from office_ip_policy import check_office_ip, random_office_ip
from package_runtime import data_dir, instance_lock, ensure_libpcap, check_eapolclient
from nic_manager import resolve_nic, NicError, choose_dialog
from runtime_log import event

BASE = data_dir()
CFG = BASE / 'config.txt'
SERVICES = ('教育网', '联通', '移动', '电信')
STARTUP_LABEL = 'com.jmu.networkunlock.startup'
TASK_LABEL = 'com.jmu.networkunlock.autoswitch'


def validate_fields(fields):
    if len(fields) != 5:
        raise ValueError('请填写完整的五项配置。')
    user, password, address, mask, service = fields
    if not user or not password or any(c.isspace() for c in user + password) or '"' in user + password:
        raise ValueError('账号和密码不能为空，当前版本不支持其中包含空白字符。')
    if user == '202500000000' or password == 'yourpassword':
        raise ValueError('请填写自己的账号密码，不能使用示例值。')
    check_office_ip(address)
    ipaddress.IPv4Network('0.0.0.0/' + mask)
    if service not in ('0', '1', '2', '3'):
        raise ValueError('请选择运营商。')
    return fields


def read_fields():
    try:
        return validate_fields(CFG.read_text(encoding='utf-8-sig').split())
    except (OSError, ValueError):
        return ['', '', random_office_ip(), '255.255.0.0', '3']


def configure(parent):
    dialog = tk.Toplevel(parent)
    dialog.title('账号与认证设置')
    dialog.resizable(False, False)
    if parent.state() != 'withdrawn':
        dialog.transient(parent)
    values = read_fields()
    variables = [tk.StringVar(value=v) for v in values]
    labels = ['校园网账号', '密码', '办公区认证 IP', '掩码', '运营商']
    for row, label in enumerate(labels):
        ttk.Label(dialog, text=label).grid(row=row, column=0, padx=14, pady=7, sticky='w')
        if row == 4:
            picker = ttk.Combobox(dialog, values=SERVICES, state='readonly', width=27)
            picker.current(int(values[4]))
            picker.grid(row=row, column=1, padx=14, pady=7)
        else:
            ttk.Entry(dialog, textvariable=variables[row], show='*' if row == 1 else '', width=30).grid(
                row=row, column=1, padx=14, pady=7)
    hint = tk.StringVar(value='认证 IP 不等于 macOS 网卡 IP，请勿照搬到网卡设置。')

    def randomize_address():
        variables[2].set(random_office_ip(variables[2].get().strip()))
        hint.set('已随机选择候选 IP，保存后点击“重新认证”生效。')

    ttk.Button(dialog, text='随机 IP', command=randomize_address).grid(
        row=2, column=2, padx=(0, 14), pady=7)
    ttk.Label(dialog, textvariable=hint).grid(
        row=5, column=0, columnspan=3, padx=14, pady=8)
    saved = [False]

    def save():
        fields = [v.get() for v in variables[:4]] + [str(picker.current())]
        try:
            validate_fields(fields)
            temp = CFG.with_suffix('.tmp')
            temp.write_text(' '.join(fields) + '\n', encoding='utf-8')
            os.replace(temp, CFG)
            os.chmod(CFG, 0o600)
        except (ValueError, OSError) as exc:
            messagebox.showerror('无法保存', str(exc), parent=dialog)
            return
        saved[0] = True
        event('settings', '认证设置已保存', office_ip=fields[2], service=fields[4], reconnect_required=True)
        dialog.destroy()

    ttk.Button(dialog, text='保存', command=save).grid(row=6, column=0, columnspan=3, pady=12)
    dialog.deiconify()
    dialog.update_idletasks()
    dialog.lift()
    dialog.focus_force()
    dialog.grab_set()
    parent.wait_window(dialog)
    return saved[0]


def _launchd_plist(label):
    return Path.home() / 'Library' / 'LaunchAgents' / (label + '.plist')


def _gui_uid():
    return str(os.getuid())


def _launchctl(*args, timeout=15):
    return subprocess.run(['launchctl'] + list(args),
                          capture_output=True, timeout=timeout)


def _agent_loaded(label):
    result = _launchctl('print', 'gui/%s/%s' % (_gui_uid(), label))
    return result.returncode == 0


def _set_agent(label, enabled):
    plist = _launchd_plist(label)
    domain = 'gui/%s/%s' % (_gui_uid(), label)
    if enabled:
        if not plist.is_file():
            raise RuntimeError('launchd 模板不存在：%s，请重跑 install.sh。' % plist)
        if _agent_loaded(label):
            return
        result = _launchctl('bootstrap', 'gui/%s' % _gui_uid(), str(plist))
        if result.returncode:
            # 旧版 macOS 回退到 load。
            result = _launchctl('load', str(plist))
        if result.returncode:
            raise RuntimeError('launchd 未能启用 %s：%s' % (
                label, (result.stderr or b'').decode('utf-8', errors='replace').strip()))
    else:
        if _agent_loaded(label):
            result = _launchctl('bootout', domain)
            if result.returncode:
                result = _launchctl('unload', str(plist))
            if result.returncode:
                raise RuntimeError('launchd 未能停用 %s。' % label)


def set_autostart(enabled):
    _set_agent(STARTUP_LABEL, enabled)


def autostart_enabled():
    return _agent_loaded(STARTUP_LABEL)


def task_enabled():
    try:
        return _agent_loaded(TASK_LABEL)
    except (OSError, subprocess.TimeoutExpired):
        return False


def set_task(enabled):
    _set_agent(TASK_LABEL, enabled)


def disable_background_tasks():
    for label in (TASK_LABEL, STARTUP_LABEL):
        try:
            _set_agent(label, False)
        except RuntimeError as exc:
            raise RuntimeError('无法关闭自动任务：' + label + '：' + str(exc))


def ensure_nic():
    return resolve_nic(force=True)


def run_minimal():
    from minimal_mode import authenticate_once
    from runtime_support import read_config
    from switch_notifications import notify_result
    root = None

    def settings_root():
        nonlocal root
        if root is None:
            root = tk.Tk()
            root.withdraw()
        return root
    try:
        if not ensure_libpcap():
            notify_result('JMU 夜间联网', '系统 libpcap 不可用，认证未启动。请安装 Xcode Command Line Tools。', warning=True)
            return
        if not CFG.exists() or not read_fields()[0]:
            if not configure(settings_root()):
                return
        conf = read_config(CFG)
        try:
            adapter = ensure_nic()
        except NicError:
            if not choose_dialog(settings_root()):
                return
            adapter = ensure_nic()
        authenticate_once(conf, adapter['device'])
    except Exception as exc:
        event('minimal', '启动检查未通过', level='ERROR', reason=str(exc))
        notify_result('JMU 夜间联网', '认证未启动：' + str(exc), warning=True)
    finally:
        if root is not None:
            root.destroy()


def main():
    import control
    root = tk.Tk()
    root.withdraw()
    event('launcher', '打开助手', executable=sys.executable, data_directory=str(BASE))
    nic_warning = ''
    try:
        if not ensure_libpcap():
            messagebox.showerror('启动检查未通过', '系统 libpcap 不可用，请先安装 Xcode Command Line Tools。', parent=root)
            root.destroy()
            return
        if check_eapolclient():
            nic_warning = '检测到系统 802.1X 客户端（eapolclient）正在运行，可能与本程序争抢认证。请在“系统设置 → 网络”里删除该有线网口的 802.1X 配置。'
        if not CFG.exists() or not read_fields()[0]:
            if not configure(root):
                root.destroy()
                return
        try:
            ensure_nic()
        except NicError as exc:
            nic_warning = str(exc)
    except Exception as exc:
        messagebox.showerror('启动检查未通过', str(exc), parent=root)
        root.destroy()
        return

    class MacApp(control.App):
        def _connect_bypass(self):
            with instance_lock('authentication') as acquired:
                if acquired:
                    return super()._connect_bypass()
                self.root.after(0, lambda: self.tip.config(text='另一个认证操作正在运行，请稍后再试'))

        def _connect_normal(self, svc):
            with instance_lock('authentication') as acquired:
                if acquired:
                    return super()._connect_normal(svc)
                self.root.after(0, lambda: self.tip.config(text='另一个认证操作正在运行，请稍后再试'))

    app = MacApp(root)
    app.head.config(wraplength=330, justify='left')
    app.body.config(wraplength=500)
    app.tip.config(wraplength=500, justify='left')
    if nic_warning:
        app.tip.config(text=nic_warning)
    menubar = tk.Menu(root)
    settings = tk.Menu(menubar, tearoff=False)

    def edit_settings():
        if configure(root):
            app.tip.config(text='设置已保存；当前连接尚未更改，点击“重新认证”后生效。')
    settings.add_command(label='账号与认证设置…', command=edit_settings)
    settings.add_command(label='认证网卡…', command=lambda: choose_dialog(root))
    boot = tk.BooleanVar(value=autostart_enabled())
    try:
        enabled = task_enabled()
    except (OSError, subprocess.TimeoutExpired):
        enabled = False
    periodic = tk.BooleanVar(value=enabled)

    def change(variable, action):
        try:
            action(variable.get())
            if variable.get() and action in (set_autostart, set_task):
                from network_restore import resume
                resume()
            event('settings', '自动功能设置已更新', setting=action.__name__, enabled=variable.get())
            app.tip.config(text='自动功能设置已更新。')
        except Exception as exc:
            variable.set(not variable.get())
            event('settings', '自动功能设置失败', level='ERROR', reason=str(exc))
            messagebox.showerror('设置未生效', str(exc), parent=root)

    settings.add_checkbutton(label='登录 macOS 后自动认证', variable=boot,
                             command=lambda: change(boot, set_autostart))
    settings.add_checkbutton(label='自动切换（夜间／早间恢复）', variable=periodic,
                             command=lambda: change(periodic, set_task))
    app._automatic_stopped = lambda: (boot.set(False), periodic.set(False))
    from minimal_mode import enabled as minimal_enabled, set_enabled as save_minimal
    simple = tk.BooleanVar(value=minimal_enabled())

    def change_minimal():
        try:
            if simple.get():
                set_autostart(False)
                if task_enabled():
                    set_task(False)
                boot.set(False)
                periodic.set(False)
            save_minimal(simple.get())
            event('settings', '最简模式设置已更新', enabled=simple.get())
            if simple.get():
                app.alive = False
                root.destroy()
            else:
                app.tip.config(text='已恢复完整模式。自动功能可在设置中按需启用。')
        except Exception as exc:
            simple.set(not simple.get())
            app.tip.config(text='最简模式未能更新：' + str(exc))
    settings.add_separator()
    settings.add_checkbutton(label='最简模式（下次打开直接认证）', variable=simple, command=change_minimal)
    from runtime_log import debug_enabled, set_debug_logging
    detailed = tk.BooleanVar(value=debug_enabled())
    settings.add_checkbutton(label='详细日志（排障时启用）', variable=detailed,
                             command=lambda: change(detailed, set_debug_logging))
    settings.add_separator()
    settings.add_command(label='编辑节假日', command=lambda: control.open_path(str(BASE / 'holidays.txt')))
    settings.add_command(label='打开日志文件夹', command=lambda: control.open_path(str(BASE)))
    menubar.add_cascade(label='设置', menu=settings)
    root.config(menu=menubar)
    try:
        root.mainloop()
    finally:
        app.alive = False


def dispatch():
    if len(sys.argv) > 1 and sys.argv[1] == '--self-test':
        from selftest_macos import run
        run(Path(sys.argv[2]))
        return
    from minimal_mode import enabled as minimal_enabled, shift_requested
    if len(sys.argv) > 1 and sys.argv[1] in ('--startup-guard', '--auto-switch'):
        from network_restore import paused
        if paused():
            event('launcher', '用户已停止认证，不执行后台任务', level='DEBUG')
            return
        if minimal_enabled():
            event('launcher', '最简模式不执行后台任务', mode=sys.argv[1])
            return
        with instance_lock('authentication') as acquired:
            if not acquired:
                event('launcher', '后台任务跳过', reason='另一个认证或验证任务正在执行', mode=sys.argv[1])
                return
            if sys.argv[1] == '--startup-guard':
                import startup_guard
                raise SystemExit(startup_guard.ensure_connected())
            import auto_switch
            sys.argv = [sys.argv[0]]
            raise SystemExit(auto_switch.main())
    simple = ('--minimal' in sys.argv or minimal_enabled()) and '--full' not in sys.argv and not shift_requested()
    with instance_lock('ui') as acquired:
        if not acquired:
            if simple:
                from switch_notifications import notify_result
                notify_result('JMU 夜间联网', '已有窗口或认证操作正在运行，请稍后再试。', warning=True)
                return
            messagebox.showinfo('JMU 夜间联网', '助手已经打开，请查看已有窗口。')
            return
        run_minimal() if simple else main()


if __name__ == '__main__':
    try:
        dispatch()
    except SystemExit:
        raise
    except Exception:
        if '--self-test' in sys.argv:
            raise SystemExit(1)
        import traceback
        error = traceback.format_exc()
        event('launcher', '启动异常', level='ERROR', reason=error)
        try:
            root = tk.Tk()
            root.withdraw()
            messagebox.showerror('JMU 夜间联网启动失败', '程序未能完成启动，请查看“程序/runtime.log”。')
            root.destroy()
        except Exception:
            pass
        raise SystemExit(1)
