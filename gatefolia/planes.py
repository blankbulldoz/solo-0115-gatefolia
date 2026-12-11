from .faults import Rejected
from .geometry import Clock
from .limits import HEADER_BYTES


def decode(clock: Clock, body: memoryview) -> bytes:
    width = clock.plane_bytes
    expected = width * clock.lanes
    if len(body) != expected:
        raise Rejected("plane_size", "位平面长度与闸位或拍数不符", offset=HEADER_BYTES + min(expected, len(body)))
    used = clock.ticks % 8
    if used:
        for tail in range(width - 1, expected, width):
            if body[tail] >> used:
                raise Rejected("pad_bits", "位平面的未用尾位应为零", offset=HEADER_BYTES + tail)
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
