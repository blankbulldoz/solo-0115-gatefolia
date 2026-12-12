from hashlib import sha256
from struct import pack

from .program import Program


def packet_hasher():
    """与 packet_identity 同源的增量摘要器，供分段收件逐片累积。"""
    return sha256()


def packet_identity(raw: bytes) -> str:
    return sha256(raw).hexdigest()


def wave_identity(program: Program) -> str:
    clock = program.clock
    fingerprint = sha256(b"gatefolia-wave-v1\0" + pack("<BII", clock.lanes, clock.tick_us, clock.ticks))
    fingerprint.update(program.wave)
    return fingerprint.hexdigest()
