from .faults import Rejected
from .geometry import Clock
from .program import Program

NAMES = {"ladder": "梯脉", "together": "齐亮", "close-return": "贴边复开"}


def shape(name: str) -> Program:
    wave = bytearray(29)
    plans = {
        "ladder": ((0, 2, 7), (0, 14, 19), (1, 7, 11), (1, 19, 24), (2, 11, 14), (3, 24, 27)),
        "together": ((0, 2, 7), (1, 2, 7), (2, 11, 14), (3, 24, 27)),
        "close-return": ((0, 2, 7), (0, 8, 13), (1, 13, 17), (3, 24, 27)),
    }
    if name not in plans:
        raise Rejected("sample_missing", "没有此合成样件", status=404)
    for lane, lo, hi in plans[name]:
        for tick in range(lo, hi):
            wave[tick] |= 1 << lane
    return Program(Clock(4, 20, len(wave)), bytes(wave))
