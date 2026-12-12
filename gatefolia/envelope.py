from dataclasses import dataclass
from struct import Struct
from zlib import crc32

from .faults import Rejected
from .geometry import Clock
from .limits import HEADER_BYTES, MAX_PACKET, TRAILER_BYTES

MAGIC = b"GFOL"
HEADER = Struct("<4sBBHIII")
CRC = Struct("<I")


@dataclass(frozen=True, slots=True)
class Heading:
    """头部声明的接收边界：版本、时序几何和正文长度，后续切片按此划分。"""
    version: int
    clock: Clock
    size: int

    @property
    def crc_at(self):
        return HEADER_BYTES + self.size

    @property
    def total(self):
        return self.crc_at + TRAILER_BYTES


@dataclass(frozen=True, slots=True)
class Envelope:
    version: int
    clock: Clock
    body: memoryview


def heading(raw) -> Heading:
    """校验 20 字节固定头并给出接收边界，整件与分段读取共用这一套声明检查。"""
    magic, version, lanes, flags, tick_us, ticks, size = HEADER.unpack_from(raw)
    if magic != MAGIC:
        raise Rejected("magic", "谱件识别字错误", offset=0)
    if version not in (1, 2):
        raise Rejected("version", "本站不支持这代格式", offset=4)
    if flags:
        raise Rejected("reserved", "保留位应为零", offset=6)
    clock = Clock(lanes, tick_us, ticks)
    if size > MAX_PACKET - HEADER_BYTES - TRAILER_BYTES:
        raise Rejected("declared_limit", "正文长度声明越界", offset=16)
    return Heading(version, clock, size)


def read(raw: bytes) -> Envelope:
    length = len(raw)
    if length > MAX_PACKET:
        raise Rejected("packet_limit", "谱件超过最大字节数", offset=MAX_PACKET)
    if length < HEADER_BYTES:
        raise Rejected("short_header", "谱件头部未收完整", offset=length)
    head = heading(raw)
    crc_at = head.crc_at
    expected = head.total
    if length != expected:
        code = "truncated" if length < expected else "trailing"
        raise Rejected(code, "实际字节数与声明不符", offset=min(length, expected))
    view = memoryview(raw)
    if crc32(view[:crc_at]) != CRC.unpack_from(view, crc_at)[0]:
        raise Rejected("checksum", "包络校验不符", offset=crc_at)
    return Envelope(head.version, head.clock, view[HEADER_BYTES:crc_at])


def write(version: int, clock: Clock, body: bytes) -> bytes:
    wire = HEADER.pack(MAGIC, version, clock.lanes, 0, clock.tick_us, clock.ticks, len(body)) + body
    return wire + CRC.pack(crc32(wire))
