# -*- coding: utf-8 -*-
"""办公区认证 IP 策略（macOS 版）。

夜间方案第一阶段借用一个办公区认证 IP 完成教育网认证。
`172.20.1.11` 是保留地址，不可直接使用；个人确认可用的地址可写进
`personal_office_ip.txt`（一行一个地址）来豁免。
随机候选池：172.20.1/2/3/4/8 五个 /24 段，末位 1-254，排除保留地址。
"""
import ipaddress
import secrets
from package_runtime import data_dir

DEFAULT_OFFICE_IP = '172.20.1.10'
RESERVED_OFFICE_IP = '172.20.1.11'
RANDOM_OFFICE_SEGMENTS = ('172.20.1', '172.20.2', '172.20.3', '172.20.4', '172.20.8')
_RANDOM_OFFICE_POOL = tuple(
    '%s.%d' % (segment, host)
    for segment in RANDOM_OFFICE_SEGMENTS
    for host in range(1, 255)
    if '%s.%d' % (segment, host) != RESERVED_OFFICE_IP
)


def random_office_ip(current=None):
    """从候选池随机取一个地址（抽样不等于已验证可用）。"""
    pool = [addr for addr in _RANDOM_OFFICE_POOL if addr != current]
    return secrets.choice(pool)


def check_office_ip(address):
    """校验办公区认证 IP；命中保留地址且未登记个人豁免时报错。"""
    normalized = str(ipaddress.IPv4Address(address))
    if normalized == RESERVED_OFFICE_IP:
        try:
            personal = (data_dir() / 'personal_office_ip.txt').read_text(encoding='ascii').strip()
        except OSError:
            personal = ''
        if personal != normalized:
            raise ValueError('172.20.1.11 是本分享包的保留地址，请填写其他已确认适用的办公区认证 IP。')
    return normalized
