from struct import Struct

from .faults import Rejected
from .geometry import Clock
from .limits import EDGE_BYTES, HEADER_BYTES

ENTRY = Struct("<IB")


def decode(clock: Clock, body: memoryview) -> bytes:
    if len(body) % EDGE_BYTES:
        raise Rejected("partial_edge", "边沿记录未收完整", offset=HEADER_BYTES + len(body))
    wave = bytearray(clock.ticks)
    after = 0
    previous = -1
    mask = 0
    for index, (tick, change) in enumerate(ENTRY.iter_unpack(body)):
        offset = HEADER_BYTES + index * EDGE_BYTES
        if tick >= clock.ticks or tick <= previous:
            raise Rejected("edge_order", "边沿拍号越界或未严格递增", offset=offset)
        if not change or change & ~clock.active_bits:
            raise Rejected("edge_mask", "边沿翻转掩码无效", offset=offset + 4)
        wave[after:tick] = bytes((mask,)) * (tick - after)
        mask ^= change
        previous = after = tick
    wave[after:] = bytes((mask,)) * (clock.ticks - after)
    return bytes(wave)


def encode(wave: bytes) -> bytes:
    body = bytearray()
    previous = 0
    for tick, level in enumerate(wave):
        if level != previous:
            body.extend(ENTRY.pack(tick, level ^ previous))
            previous = level
    return bytes(body)
