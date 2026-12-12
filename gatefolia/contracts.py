from base64 import b64decode, b64encode
from binascii import Error as Base64Error
import re

from .faults import Rejected
from .limits import MAX_PACKET
from .policy import Policy

READBACK = re.compile(r"[A-Za-z0-9_.:-]{1,64}\Z")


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


def policy(container):
    return Policy(integer(container, "parallel", "同时开启数"), integer(container, "dark", "最短暗隔"))


def digest(value):
    if not isinstance(value, str) or re.fullmatch(r"[a-f0-9]{64}", value) is None:
        raise Rejected("digest", "摘要须为 64 位小写十六进制字符")
    return value


def readback_name(container, key="readback"):
    value = container.get(key)
    if not isinstance(value, str) or READBACK.fullmatch(value) is None:
        raise Rejected("readback_required", "回读编号须为 1–64 个字母、数字或 _.:-")
    return value


def readback_key(value):
    if READBACK.fullmatch(value) is None:
        raise Rejected("readback_missing", "回读编号格式无效", status=404)
    return value


def segments(container):
    value = container.get("segments")
    if not isinstance(value, list):
        raise Rejected("segment_required", "请提交分段回读列表")
    return value


def revision(container):
    if "revision" not in container or container["revision"] is None:
        return None
    value = container["revision"]
    if type(value) is not int or value < 1:
        raise Rejected("revision", "依据的结论版本须为正整数")
    return value
