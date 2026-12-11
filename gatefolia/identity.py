from hashlib import sha256
from struct import pack

from .program import Program


def packet_identity(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def wave_identity(program: Program) -> str:
    clock = program.clock
    fingerprint = sha256(b"gatefolia-wave-v1\0" + pack("<BII", clock.lanes, clock.tick_us, clock.ticks))
    fingerprint.update(program.wave)
    return fingerprint.hexdigest()
