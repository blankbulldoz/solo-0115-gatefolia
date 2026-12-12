from base64 import b64decode, b64encode
from binascii import Error as Base64Error
import re

from .faults import Rejected
from .limits import MAX_PACKET
from .policy import Policy


def packet(value):
    maximum = 4 * ((MAX_PACKET + 2) // 3)
    if not isinstance(value, str):
        raise Rejected("required_packet", "请提交谱件字节")
    if len(value) > maximum:
        raise Rejected("packet_limit", "谱件超过最大字节数", status=413)
    try:
        return b64decode(value, validate=True)
    except (Base64Error, ValueError) as exc:
        raise Rejected("base64", "谱件传输编码无效") from exc


def binary(raw):
    return b64encode(raw).decode("ascii")


def integer(container, key, label):
    value = container.get(key)
    if type(value) is not int:
        raise Rejected("integer", f"{label}须填写整数")
    return value


def fraction(container, key, label):
    value = container.get(key)
    if type(value) not in (int, float) or isinstance(value, bool) or not 0.0 <= float(value) <= 1.0:
        raise Rejected("fraction", f"{label}须为 0 至 1 之间的小数")
    return float(value)


def policy(container):
    return Policy(integer(container, "parallel", "同时开启数"), integer(container, "dark", "最短暗隔"))


def digest(value):
    if not isinstance(value, str) or re.fullmatch(r"[a-f0-9]{64}", value) is None:
        raise Rejected("digest", "摘要须为 64 位小写十六进制字符")
    return value
