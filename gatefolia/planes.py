from .faults import Rejected
from .geometry import Clock
from .limits import HEADER_BYTES


class Reader:
    """第二代位平面正文的流式读取：逐段接收字节，首处内层故障记入 error，不再抛出。

    故障类别与绝对偏移和整件读取一致；调用方按包络契约在包络校验通过后才查看。
    """

    def __init__(self, clock: Clock, size: int):
        self.error = None
        self._wave = None
        expected = clock.plane_bytes * clock.lanes
        if size != expected:
            self.error = Rejected("plane_size", "位平面长度与闸位或拍数不符",
                                  offset=HEADER_BYTES + min(expected, size))
            return
        self._clock = clock
        self._width = clock.plane_bytes
        self._used = clock.ticks % 8
        self._wave = bytearray(clock.ticks)
        self._offset = 0

    @property
    def held_bytes(self):
        return 0

    def accept(self, data):
        if self.error is not None:
            return
        clock = self._clock
        width = self._width
        used = self._used
        wave = self._wave
        ticks = clock.ticks
        for value in data:
            at = self._offset
            lane, column = divmod(at, width)
            if used and column == width - 1 and value >> used:
                self.error = Rejected("pad_bits", "位平面的未用尾位应为零", offset=HEADER_BYTES + at)
                return
            lane_bit = 1 << lane
            base = column * 8
            while value:
                low = value & -value
                tick = base + low.bit_length() - 1
                if tick < ticks:
                    wave[tick] |= lane_bit
                value ^= low
            self._offset = at + 1

    def close(self):
        if self.error is not None:
            return None
        return bytes(self._wave)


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
