# -*- coding: utf-8 -*-
"""macOS 版无副作用自检：只做检查，不认证、不改配置、不碰网络。

用法：python3 app/selftest_macos.py --report /tmp/jmu-selftest.json
或经由 launcher.py --self-test <报告路径> 调用。
输出 JSON：{"ok": true/false, "checks": [...], "error": ...}
"""
import datetime
import json
import os
from pathlib import Path


def run(report):
    results = []
    try:
        import launcher
        import control
        import auto_switch
        import startup_guard
        import schedule
        import office_ip_policy
        import nic_manager
        from package_runtime import data_dir, app_command, instance_lock, ensure_libpcap, command_matches
        base = data_dir()
        assert Path(control.BASE) == base
        assert Path(auto_switch.BASE) == base
        assert Path(startup_guard.BASE) == base
        assert Path(schedule.HOLIDAY_FILE).parent == base
        results.append('imports_and_stable_paths')

        # 系统 libpcap 可加载。
        assert ensure_libpcap(), '系统 libpcap 不可用'
        results.append('system_libpcap_available')

        # 核心二进制存在且可执行（已安装的 app/jmusupplicant，或刚构建的 build/）。
        candidates = [base / 'jmusupplicant', base.parent / 'build' / 'jmusupplicant']
        binary = next((p for p in candidates if p.is_file() and os.access(p, os.X_OK)), None)
        assert binary is not None, '找不到可执行的 jmusupplicant（请先跑 ./build.sh 或 ./install.sh）'
        results.append('core_binary_present:' + str(binary))

        # launchd 模板语法正确（不加载）。
        import subprocess
        for name in ('startup', 'autoswitch'):
            plist = base.parent / 'launchd' / ('com.jmu.networkunlock.%s.plist' % name)
            assert plist.is_file(), name
            result = subprocess.run(['plutil', '-lint', str(plist)], capture_output=True, timeout=10)
            assert result.returncode == 0, 'plist 语法错误：' + name
        results.append('launchd_templates_valid')

        # 后台命令构造与比对。
        for mode in ('auto-switch', 'startup-guard'):
            command = app_command(mode)
            assert command[-1] == '--' + mode
            assert command_matches(command, mode)
            assert not command_matches(command, 'auto-switch' if mode == 'startup-guard' else 'startup-guard')
        results.append('background_commands_match')

        # 跨进程互斥：第二次加锁必须失败。
        with instance_lock('selftest') as first:
            assert first
            with instance_lock('selftest') as second:
                assert not second
        results.append('instance_lock_exclusive')

        # 时间规则（2026-12-07 是周一，2026-12-11 是周五，均非节假日）。
        monday = datetime.datetime(2026, 12, 7, 22, 59)
        assert not schedule.is_blackout(monday)
        assert schedule.is_blackout(datetime.datetime(2026, 12, 7, 23, 0))
        assert schedule.is_blackout(datetime.datetime(2026, 12, 8, 5, 59))
        assert not schedule.is_blackout(datetime.datetime(2026, 12, 8, 6, 0))
        assert not schedule.is_blackout(datetime.datetime(2026, 12, 11, 23, 30))
        assert schedule.is_blackout(datetime.datetime(2026, 12, 12, 0, 30))
        assert schedule.should_prepare_bypass(datetime.datetime(2026, 12, 7, 22, 55))
        assert not schedule.should_prepare_bypass(datetime.datetime(2026, 12, 7, 22, 50))
        assert not schedule.is_blackout(datetime.datetime(2026, 1, 1, 12, 0))  # 元旦节假日
        results.append('schedule_rules')

        # 办公区 IP 规则。
        assert launcher.read_fields()[2] in office_ip_policy._RANDOM_OFFICE_POOL
        assert office_ip_policy.random_office_ip() in office_ip_policy._RANDOM_OFFICE_POOL
        assert office_ip_policy.check_office_ip('172.20.1.10') == '172.20.1.10'
        try:
            office_ip_policy.check_office_ip('172.20.1.11')
        except ValueError:
            pass
        else:
            raise AssertionError('保留地址 172.20.1.11 未被拒绝')
        results.append('office_ip_policy')

        # 配置模板：示例值必须被拒绝（防止用户直接拿模板认证）。
        try:
            launcher.validate_fields(['202500000000', 'yourpassword', '172.20.1.10', '255.255.0.0', '3'])
        except ValueError:
            pass
        else:
            raise AssertionError('示例账号密码未被拒绝')
        good = launcher.validate_fields(['202500000001', 's3cret-pwd', '172.20.1.10', '255.255.0.0', '3'])
        assert good[0] == '202500000001' and good[4] == '3'
        results.append('config_validation')

        # 网卡选择逻辑（纯函数，不碰真实网卡）。
        first = dict(device='en7', name='USB 10/100/1000 LAN', status='Up', wired=True, ip='')
        second = dict(first, device='en8', name='USB 10/100/1000 LAN 2')
        assert nic_manager.select_adapter([first], 'en9') == first
        assert nic_manager.select_adapter([first, second], second['device']) == second
        usb = dict(first, device='en9', wired=False, selectable=True)
        assert nic_manager.select_adapter([usb], usb['device']) == usb
        try:
            nic_manager.select_adapter([usb])
        except nic_manager.NicError:
            pass
        else:
            raise AssertionError('未明确的有线类型被直接接受')
        for candidates in ([first, second], [dict(first, wired=False)], [dict(first, status='Disconnected')]):
            try:
                nic_manager.select_adapter(candidates)
            except nic_manager.NicError:
                pass
            else:
                raise AssertionError('多网卡/未连接网卡被直接接受')
        results.append('adapter_selection')

        report.write_text(json.dumps({'ok': True, 'checks': results}, ensure_ascii=False, indent=2),
                          encoding='utf-8')
    except Exception:
        import traceback
        report.write_text(json.dumps({'ok': False, 'checks': results, 'error': traceback.format_exc()},
                                     ensure_ascii=False, indent=2), encoding='utf-8')
        raise


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--report', type=Path, default=Path('/tmp/jmu-selftest.json'))
    args = parser.parse_args()
    run(args.report)
    print(args.report.read_text(encoding='utf-8'))
