from .faults import Rejected
from .geometry import Clock
from .program import Program

NAMES = {"ladder": "梯脉", "together": "齐亮", "close-return": "贴边复开",
         "shift-a": "换班甲", "shift-b": "换班乙"}

# (lane, open_at, close_at) over 29 ticks; lanes are numbered from zero.
PLANS = {
    "ladder": ((0, 2, 7), (0, 14, 19), (1, 7, 11), (1, 19, 24), (2, 11, 14), (3, 24, 27)),
    "together": ((0, 2, 7), (1, 2, 7), (2, 11, 14), (3, 24, 27)),
    "close-return": ((0, 2, 7), (0, 8, 13), (1, 13, 17), (3, 24, 27)),
    # Each passes a parallel<=1, dark>=3 policy on its own.  The earliest
    # common fully closed tick is 8, where lane 1's left run closes at 7 and
    # the right run reopens at 9: the joined gap is 2 ticks and falls below the
    # dark minimum.  Joining at 12, 15 or 17 leaves gap 4, so those pass.
    "shift-a": ((0, 1, 3), (1, 4, 7), (2, 13, 16)),
    "shift-b": ((0, 4, 6), (1, 9, 11), (2, 12, 14)),
}


def plan(name: str):
    if name not in PLANS:
        raise Rejected("sample_missing", "没有此合成样件", status=404)
    return PLANS[name]


def shape(name: str) -> Program:
    wave = bytearray(29)
    for lane, lo, hi in plan(name):
        for tick in range(lo, hi):
            wave[tick] |= 1 << lane
    return Program(Clock(4, 20, len(wave)), bytes(wave))
