"""逐片收件对照整件读取：切片矩阵、提前结束、拒收次序、会话隔离与常驻工作缓冲。

整件入口 codec.decode 与分段契约 codec.Receiver 共用同一接收边界，本模块用
逐字节切片、夹空片、在校验字段中间换片和提前结束对照两种读法，故障类别与
原件绝对偏移必须相同；并在 327,704 字节满长输入、每片至多 4 KiB 时核查
解码端常驻工作缓冲不超过 192 KiB。
"""
import random
from hashlib import sha256

from . import codec, envelope, samples
from .codec import Receiver, decode
from .edges import ENTRY
from .faults import Rejected
from .geometry import Clock
from .limits import HEADER_BYTES, MAX_PACKET
from .program import Program
from .sample_waves import shape

WORKING_LIMIT = 192 * 1024
SLICE_LIMIT = 4096


def _outcome(call):
    try:
        intake = call()
    except Rejected as exc:
        return ("rejected", exc.code, exc.offset, str(exc))
    return ("intake", intake)


def _key(outcome):
    if outcome[0] == "rejected":
        return outcome
    intake = outcome[1]
    return ("intake", intake.version, intake.body_bytes, intake.packet_id, intake.wave_id,
            intake.program.clock, intake.program.wave)


def _fed(raw, pieces):
    receiver = Receiver()
    for piece in pieces:
        receiver.feed(piece)
    return receiver.finish()


def _same(have, want, label):
    if _key(have) != _key(want):
        raise RuntimeError(f"{label}: {_key(have)!r} != {_key(want)!r}")


def _heading(raw):
    if len(raw) < HEADER_BYTES:
        return None
    try:
        return envelope.heading(raw[:HEADER_BYTES])
    except Rejected:
        return None


def _chunkings(raw):
    """同一份字节的多种交片方式：整片、逐字节、定长、夹空片、校验字段中间换片、混合与随机。"""
    n = len(raw)
    yield "whole", [raw]
    yield "bytes", [raw[i:i + 1] for i in range(n)]
    yield "4k", [raw[i:i + SLICE_LIMIT] for i in range(0, n, SLICE_LIMIT)]
    yield "7", [raw[i:i + 7] for i in range(0, n, 7)]
    hollow = [b""]
    for i in range(0, n, SLICE_LIMIT):
        hollow += [raw[i:i + SLICE_LIMIT], b""]
    yield "hollow", hollow
    head = _heading(raw)
    if head is not None:
        at = head.crc_at
        for cut in (at + 1, at + 2, at + 3):
            if 0 < cut < n:
                yield f"crc-{cut}", [raw[:cut], raw[cut:]]
        if at + 3 < n:
            yield "crc-parts", [raw[:at + 1], raw[at + 1:at + 3], raw[at + 3:]]
        end = min(head.total, n)
        mixed = [raw[i:i + 1] for i in range(min(HEADER_BYTES, n))]
        mixed += [raw[i:min(i + SLICE_LIMIT, at)] for i in range(HEADER_BYTES, min(at, n), SLICE_LIMIT)]
        mixed += [raw[i:i + 1] for i in range(min(at, n), end)]
        if end < n:
            mixed.append(raw[end:])
        yield "mixed", mixed
    rng = random.Random(n)
    for trial in range(3):
        pieces, i = [], 0
        while i < n:
            step = rng.choice((0, 1, 2, 3, 5, 7, 64, 1024, SLICE_LIMIT))
            pieces.append(raw[i:i + step])
            i += step
        yield f"random-{trial}", pieces


def _prefix_points(raw):
    n = len(raw)
    points = {0, 1, 7, 19, 20, 21, 23, 24, 25, 26, n // 2, n - 2, n - 1, n}
    head = _heading(raw)
    if head is not None:
        at = head.crc_at
        points |= {at - 1, at, at + 1, at + 2, at + 3, head.total - 1, head.total}
    return sorted(point for point in points if 0 <= point <= n)


def _three(raw):
    n = len(raw)
    first, second = n // 3, 2 * n // 3
    return [b"", raw[:first], b"", raw[first:second], b"", raw[second:], b""]


def _cases():
    cases = []

    def valid(label, program, version):
        cases.append((label, codec.encode(program, version), ("intake", program)))

    def faulty(label, raw, code, offset):
        cases.append((label, raw, ("rejected", code, offset)))

    for name in ("ladder", "together", "close-return"):
        for version in (1, 2):
            valid(f"{name}-v{version}", shape(name), version)
    quiet = Program(Clock(2, 100, 5), bytes(5))
    valid("quiet-v1", quiet, 1)
    valid("quiet-v2", quiet, 2)
    even = Program(Clock(3, 10, 32), bytes((i // 3) % 4 for i in range(32)))
    valid("even-v2", even, 2)
    dense = Program(Clock(1, 1, 65536), bytes((i + 1) & 1 for i in range(65536)))
    valid("max-v1", dense, 1)
    full = Program(Clock(8, 1000, 65536), bytes([0xFF]) * 65536)
    valid("max-v2", full, 2)

    good1 = codec.encode(shape("ladder"), 1)
    faulty("empty", b"", "short_header", 0)
    faulty("stub", b"GFOL", "short_header", 4)
    faulty("header-part", good1[:19], "short_header", 19)
    faulty("over-limit", b"\x00" * (MAX_PACKET + 1), "packet_limit", MAX_PACKET)

    def tamper(raw, **edits):
        blob = bytearray(raw)
        for at, value in edits.items():
            blob[int(at)] = value
        return bytes(blob)

    faulty("magic", tamper(good1, **{"0": good1[0] ^ 1}), "magic", 0)
    faulty("version", tamper(good1, **{"4": 9}), "version", 4)
    faulty("reserved", tamper(good1, **{"6": 1}), "reserved", 6)
    faulty("lanes-zero", tamper(good1, **{"5": 0}), "clock_bounds", 5)
    faulty("lanes-nine", tamper(good1, **{"5": 9}), "clock_bounds", 5)
    faulty("tick-us-zero", tamper(good1, **{"8": 0, "9": 0, "10": 0, "11": 0}), "clock_bounds", 8)
    faulty("ticks-zero", tamper(good1, **{"12": 0, "13": 0, "14": 0, "15": 0}), "clock_bounds", 12)
    declared = good1[:16] + (MAX_PACKET - 23).to_bytes(4, "little") + good1[20:]
    faulty("declared-limit", declared, "declared_limit", 16)
    faulty("truncated-tail", good1[:-2], "truncated", 57)
    faulty("truncated-body", good1[:30], "truncated", 30)
    faulty("truncated-crc", good1[:57], "truncated", 57)
    faulty("trailing", good1 + b"\x00", "trailing", 59)
    faulty("checksum", samples.issue("ladder", 1, "bad-crc"), "checksum", 55)
    faulty("checksum-body", tamper(good1, **{"30": good1[30] ^ 1}), "checksum", 55)

    def record(tick, mask):
        return ENTRY.pack(tick, mask)

    clock10 = Clock(1, 1, 10)
    faulty("partial-edge", envelope.write(1, clock10, record(2, 1) + b"\x01"), "partial_edge", 26)
    faulty("edge-order-same", envelope.write(1, clock10, record(2, 1) + record(2, 1)), "edge_order", 25)
    faulty("edge-order-late", envelope.write(1, clock10, record(10, 1)), "edge_order", 20)
    faulty("edge-mask-zero", envelope.write(1, clock10, record(2, 0)), "edge_mask", 24)
    faulty("edge-mask-stray", envelope.write(1, clock10, record(2, 2)), "edge_mask", 24)
    plane_clock = Clock(4, 20, 29)
    faulty("plane-size-short", envelope.write(2, plane_clock, bytes(15)), "plane_size", 35)
    faulty("plane-size-over", envelope.write(2, plane_clock, bytes(17)), "plane_size", 36)
    faulty("pad-bits", samples.issue("ladder", 2, "inner"), "pad_bits", 23)
    faulty("inner-edge", samples.issue("ladder", 1, "inner"), "edge_mask", 24)

    inner1 = samples.issue("ladder", 1, "inner")
    blob = bytearray(inner1)
    blob[6] = 1
    blob[-1] ^= 1
    faulty("all-broken", bytes(blob[:-3]), "reserved", 6)
    blob = bytearray(inner1)
    blob[16:20] = (MAX_PACKET - 23).to_bytes(4, "little")
    blob[-1] ^= 1
    faulty("declared-plus", bytes(blob), "declared_limit", 16)
    blob = bytearray(inner1)
    blob[-1] ^= 1
    faulty("length-plus", bytes(blob) + b"\x00\x00", "trailing", 59)
    blob = bytearray(inner1)
    blob[-1] ^= 1
    faulty("crc-plus-inner", bytes(blob), "checksum", 55)
    blob = bytearray(inner1)
    blob[0] ^= 1
    blob[6] = 1
    faulty("magic-plus-all", bytes(blob), "magic", 0)
    return cases


def _check_case(label, raw, expect):
    whole = _outcome(lambda: decode(raw))
    if expect[0] == "intake":
        if whole[0] != "intake":
            raise RuntimeError(f"{label}: 整件读取未通过 {whole!r}")
        program = expect[1]
        intake = whole[1]
        if (intake.program.wave, intake.program.clock) != (program.wave, program.clock):
            raise RuntimeError(f"{label}: 谱件内容与源不符")
        if intake.packet_id != sha256(raw).hexdigest():
            raise RuntimeError(f"{label}: 原件摘要不符")
    elif whole[:3] != expect:
        raise RuntimeError(f"{label}: 整件读取 {whole[:3]!r} != {expect!r}")
    checks = 0
    for pattern, pieces in _chunkings(raw):
        _same(_outcome(lambda: _fed(raw, pieces)), whole, f"{label}/{pattern}")
        checks += 1
    for point in _prefix_points(raw):
        prefix = raw[:point]
        _same(_outcome(lambda: _fed(prefix, _three(prefix))),
              _outcome(lambda: decode(prefix)), f"{label}/prefix-{point}")
        checks += 1
    return checks


def _check_sessions(good, bad):
    receiver = Receiver()
    receiver.feed(bad[:30])
    receiver.feed(bad[30:])
    first = _outcome(receiver.finish)
    if first[0] != "rejected":
        raise RuntimeError("坏件未拒收")
    _same(_outcome(receiver.finish), first, "latched-finish")
    _same(_outcome(lambda: receiver.feed(b"\x00")), first, "latched-feed")
    fresh = Receiver()
    fresh.feed(good)
    intake = fresh.finish()
    again = _outcome(fresh.finish)
    if again[:2] != ("rejected", "receiver_closed"):
        raise RuntimeError(f"交付后未关闭 {again!r}")
    if _outcome(lambda: fresh.feed(good))[:2] != ("rejected", "receiver_closed"):
        raise RuntimeError("交付后仍能喂入")
    limited = Receiver()
    limited.feed(b"\x00" * MAX_PACKET)
    if _outcome(lambda: limited.feed(b"\x00"))[:3] != ("rejected", "packet_limit", MAX_PACKET):
        raise RuntimeError("超限未在喂入时拒收")
    reopened = Receiver()
    for piece in _three(good):
        reopened.feed(piece)
    _same(_outcome(reopened.finish), ("intake", intake), "reopened")
    return 6


def _check_working(raw):
    receiver = Receiver()
    peak = 0
    for i in range(0, len(raw), SLICE_LIMIT):
        receiver.feed(raw[i:i + SLICE_LIMIT])
        peak = max(peak, receiver.held_bytes)
    receiver.finish()
    peak = max(peak, receiver.held_bytes)
    if peak > WORKING_LIMIT:
        raise RuntimeError(f"常驻工作缓冲 {peak} 超过 {WORKING_LIMIT}")
    return peak


def run():
    checks = 0
    cases = _cases()
    for label, raw, expect in cases:
        checks += _check_case(label, raw, expect)
    checks += _check_sessions(codec.encode(shape("ladder"), 2), samples.issue("ladder", 1, "bad-crc"))
    peaks = {}
    for label, raw, expect in cases:
        if label.startswith("max-"):
            peaks[label] = _check_working(raw)
            checks += 1
    return {"cases": len(cases), "checks": checks, "peak_working_bytes": peaks,
            "working_limit": WORKING_LIMIT}


if __name__ == "__main__":
    import json

    print(json.dumps({"workflow": "chunks", **run()}, ensure_ascii=False))
