from struct import Struct

from .faults import Rejected
from .geometry import Clock
from .limits import EDGE_BYTES, HEADER_BYTES

ENTRY = Struct("<IB")


class Reader:
    """第一代边沿正文的流式读取：逐段接收字节，首处内层故障记入 error，不再抛出。

    故障类别与绝对偏移和整件读取一致；调用方按包络契约在包络校验通过后才查看。
    """

    def __init__(self, clock: Clock, size: int):
        self.error = None
        self._pending = bytearray()
        self._wave = None
        if size % EDGE_BYTES:
            self.error = Rejected("partial_edge", "边沿记录未收完整", offset=HEADER_BYTES + size)
            return
        self._clock = clock
        self._wave = bytearray(clock.ticks)
        self._index = 0
        self._previous = -1
        self._mask = 0
        self._after = 0

    @property
    def held_bytes(self):
        return len(self._pending)

    def _step(self, tick, change):
        offset = HEADER_BYTES + self._index * EDGE_BYTES
        if tick >= self._clock.ticks or tick <= self._previous:
            self.error = Rejected("edge_order", "边沿拍号越界或未严格递增", offset=offset)
            return False
        if not change or change & ~self._clock.active_bits:
            self.error = Rejected("edge_mask", "边沿翻转掩码无效", offset=offset + 4)
            return False
        self._wave[self._after:tick] = bytes((self._mask,)) * (tick - self._after)
        self._mask ^= change
        self._previous = self._after = tick
        self._index += 1
        return True

    def accept(self, data):
        if self.error is not None:
            return
        pending = self._pending
        if pending:
            need = EDGE_BYTES - len(pending)
            pending += data[:need]
            data = data[need:]
            if len(pending) < EDGE_BYTES:
                return
            if not self._step(*ENTRY.unpack(pending)):
                return
            del pending[:]
        whole = len(data) // EDGE_BYTES * EDGE_BYTES
        for tick, change in ENTRY.iter_unpack(data[:whole]):
            if not self._step(tick, change):
                return
        pending += data[whole:]

    def close(self):
        if self.error is not None:
            return None
        self._wave[self._after:] = bytes((self._mask,)) * (self._clock.ticks - self._after)
        return bytes(self._wave)


def encode(wave: bytes) -> bytes:
    body = bytearray()
    previous = 0
    for tick, level in enumerate(wave):
        if level != previous:
            body.extend(ENTRY.pack(tick, level ^ previous))
            previous = level
    return bytes(body)
