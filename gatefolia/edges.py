from struct import Struct

from . import diagnosis
from .faults import Rejected
from .geometry import Clock
from .limits import EDGE_BYTES, HEADER_BYTES

ENTRY = Struct("<IB")


def decode(clock: Clock, body: memoryview, raw_length: int | None = None) -> bytes:
    if len(body) % EDGE_BYTES:
        exc = Rejected("partial_edge", "边沿记录未收完整", offset=HEADER_BYTES + len(body))
        if raw_length is not None:
            diagnosis.attach_exc(exc, diagnosis.edge_evidence(
                clock, body, len(body) // EDGE_BYTES, diagnosis.evidence_limit(raw_length)))
        raise exc
    wave = bytearray(clock.ticks)
    after = 0
    previous = -1
    mask = 0
    limit = diagnosis.evidence_limit(raw_length) if raw_length is not None else diagnosis.NO_LIMIT
    for index, (tick, change) in enumerate(ENTRY.iter_unpack(body)):
        offset = HEADER_BYTES + index * EDGE_BYTES
        if tick >= clock.ticks or tick <= previous:
            raise diagnosis.attach_exc(
                Rejected("edge_order", "边沿拍号越界或未严格递增", offset=offset),
                diagnosis.edge_evidence(clock, body, index, limit))
        if not change or change & ~clock.active_bits:
            raise diagnosis.attach_exc(
                Rejected("edge_mask", "边沿翻转掩码无效", offset=offset + 4),
                diagnosis.edge_evidence(clock, body, index, limit))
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
