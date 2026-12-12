from . import envelope
from .codec import encode
from .faults import Rejected
from .limits import EDGE_BYTES
from .sample_waves import shape

FAULTS = {
    "none": "完整谱件",
    "short": "附件截断",
    "bad-crc": "校验不符",
    "inner": "内层边界故障",
    "dup-edge": "重复拍号边沿表",
    "dup-edge-crc": "重复拍号边沿表·校验不符",
    "tail-bit": "单路尾位错误位平面",
    "tail-bit-crc": "单路尾位错误位平面·校验不符",
}
# 各专用工况只在匹配的格式上成立。
VERSION_SCOPED = {"dup-edge": 1, "dup-edge-crc": 1, "tail-bit": 2, "tail-bit-crc": 2}


def issue(name, version, fault):
    if fault not in FAULTS:
        raise Rejected("sample_missing", "没有此样件工况", status=404)
    if fault in VERSION_SCOPED and VERSION_SCOPED[fault] != version:
        raise Rejected("sample_missing", "该工况仅支持对应格式的原件", status=404)
    program = shape(name)
    clean = encode(program, version)
    if fault == "none":
        return clean
    if fault == "short":
        return clean[:-2]
    if fault == "bad-crc":
        return _break_crc(clean)
    if fault in ("dup-edge", "dup-edge-crc"):
        packet = _duplicate_edge(envelope.read(clean).body, program.clock)
        return _break_crc(packet) if fault == "dup-edge-crc" else packet
    if fault in ("tail-bit", "tail-bit-crc"):
        packet = _tail_bit(envelope.read(clean).body, program.clock)
        return _break_crc(packet) if fault == "tail-bit-crc" else packet
    body = bytearray(envelope.read(clean).body)
    if version == 1:
        body[4] = 0
    else:
        body[program.clock.plane_bytes - 1] |= 0x80
    return envelope.write(version, program.clock, bytes(body))


def _break_crc(packet: bytes) -> bytes:
    return packet[:-1] + bytes((packet[-1] ^ 1,))


def _duplicate_edge(body: memoryview, clock) -> bytes:
    """在中间制造一条拍号与上一条重复的边沿，掩码仍合法，CRC 保持正确。"""
    records = len(body) // EDGE_BYTES
    if records < 3:
        raise Rejected("sample_missing", "样件边沿不足以构造重复拍号", status=404)
    target = records // 2
    previous_tick = int.from_bytes(body[(target - 1) * EDGE_BYTES:(target - 1) * EDGE_BYTES + 4], "little")
    mutated = bytearray(body)
    mutated[target * EDGE_BYTES:target * EDGE_BYTES + 4] = previous_tick.to_bytes(4, "little")
    return envelope.write(1, clock, bytes(mutated))


def _tail_bit(body: memoryview, clock) -> bytes:
    """只把第 0 路最后一个字节的一个未用高位置 1，其余路不动。"""
    mutated = bytearray(body)
    mutated[clock.plane_bytes - 1] |= 0x80
    return envelope.write(2, clock, bytes(mutated))
