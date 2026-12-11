from .codec import decode, encode
from .comparison import compare
from .faults import Rejected


def transcode(raw: bytes, version: int):
    original = decode(raw)
    output = encode(original.program, version)
    reread = decode(output)
    if original.wave_id != reread.wave_id or not compare(original.program, reread.program)["equal"]:
        raise Rejected("round_trip", "复读与原谱不一致，未发制件", status=500)
    return reread, output
