from . import diagnosis
from .faults import Rejected
from .geometry import Clock
from .limits import HEADER_BYTES


def decode(clock: Clock, body: memoryview, raw_length: int | None = None) -> bytes:
    width = clock.plane_bytes
    expected = width * clock.lanes
    if len(body) != expected:
        # 正文规模与几何不符，位平面无法按路定位，没有可给的内层局部实据。
        raise Rejected("plane_size", "位平面长度与闸位或拍数不符",
                       offset=HEADER_BYTES + min(expected, len(body)))
    used = clock.ticks % 8
    failed_lanes = set()
    first_failure = None
    if used:
        for lane in range(clock.lanes):
            tail = lane * width + width - 1
            if body[tail] >> used:
                failed_lanes.add(lane)
                if first_failure is None:
                    first_failure = HEADER_BYTES + tail
    if failed_lanes:
        exc = Rejected("pad_bits", "位平面的未用尾位应为零", offset=first_failure)
        if raw_length is not None:
            diagnosis.attach_exc(
                exc, diagnosis.plane_evidence(
                    clock, body, frozenset(failed_lanes),
                    diagnosis.evidence_limit(raw_length)))
        raise exc
    wave = bytearray(clock.ticks)
    for lane in range(clock.lanes):
        lane_bit = 1 << lane
        for column in range(width):
            cell = body[lane * width + column]
            while cell:
                low = cell & -cell
                wave[column * 8 + low.bit_length() - 1] |= lane_bit
                cell ^= low
    return bytes(wave)


def encode(clock: Clock, wave: bytes) -> bytes:
    width = clock.plane_bytes
    body = bytearray(width * clock.lanes)
    for tick, level in enumerate(wave):
        while level:
            low = level & -level
            lane = low.bit_length() - 1
            body[lane * width + tick // 8] |= 1 << (tick % 8)
            level ^= low
    return bytes(body)
