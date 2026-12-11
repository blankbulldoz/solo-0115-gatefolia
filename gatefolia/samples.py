from . import envelope
from .codec import encode
from .faults import Rejected
from .sample_waves import shape

FAULTS = {"none": "完整谱件", "short": "附件截断", "bad-crc": "校验不符", "inner": "内层边界故障"}


def issue(name, version, fault):
    if fault not in FAULTS:
        raise Rejected("sample_missing", "没有此样件工况", status=404)
    program = shape(name)
    clean = encode(program, version)
    if fault == "none":
        return clean
    if fault == "short":
        return clean[:-2]
    if fault == "bad-crc":
        return clean[:-1] + bytes((clean[-1] ^ 1,))
    body = bytearray(envelope.read(clean).body)
    if version == 1:
        body[4] = 0
    else:
        body[program.clock.plane_bytes - 1] |= 0x80
    return envelope.write(version, program.clock, bytes(body))
