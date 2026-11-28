"""Documented address exclusions for the shared package only."""
import ipaddress
import secrets
from package_runtime import data_dir

DEFAULT_OFFICE_IP = '172.20.1.10'
RESERVED_OFFICE_IP = '172.20.1.11'
RANDOM_OFFICE_SEGMENTS = ('172.20.1', '172.20.2', '172.20.3', '172.20.4', '172.20.8')
_RANDOM_OFFICE_POOL = tuple(
    f'{segment}.{host}' for segment in RANDOM_OFFICE_SEGMENTS for host in range(1, 255)
    if f'{segment}.{host}' != RESERVED_OFFICE_IP)


def random_office_ip(current=None):
    """Choose a candidate; sampling does not authenticate or establish availability."""
    return secrets.choice(tuple(address for address in _RANDOM_OFFICE_POOL if address != current))


def check_office_ip(address):
    normalized = str(ipaddress.IPv4Address(address))
    if normalized == RESERVED_OFFICE_IP:
        try:
            personal = (data_dir() / 'personal_office_ip.txt').read_text(encoding='ascii').strip()
        except OSError:
            personal = ''
        if personal != normalized:
            raise ValueError('172.20.1.11 是本分享包的保留地址，请填写其他已确认适用的办公区认证 IP。')
    return normalized
