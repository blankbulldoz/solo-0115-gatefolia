"""分页走查专用的两份确定性谱件。

- ``long_open``：闸位长时间开启并跨越 960 拍页边界，验证切分不会在
  页边界制造额外开闸（跨页高电平在两侧页里保持同一电平）。
- ``dense_flip``：8 路密集翻转、总拍数不是 8 的倍数，验证末拍不满
  整字节时逐拍掩码仍逐拍可核对、组标识与复原结果稳定。
"""
from .geometry import Clock
from .program import Program

# 三页：960 + 960 + 580，开区间 [400, 2000) 跨过第 0/1 页边界（960）
# 与第 1/2 页边界（1920），并在第 2 页内部关闭。
LONG_TICKS = 2500
LONG_SPANS = ((0, 400, 2000), (1, 900, 1920), (2, 0, 961), (3, 1919, 2500))

# 123 拍（123 % 8 = 3），每拍所有 8 路按拍号奇偶翻转，逐拍掩码在
# 0x00 与 0xFF 间密集切换；首尾再叠加不同路的短脉冲。
DENSE_TICKS = 123
DENSE_LANES = 8


def long_open() -> Program:
    wave = bytearray(LONG_TICKS)
    for lane, lo, hi in LONG_SPANS:
        for tick in range(lo, hi):
            wave[tick] |= 1 << lane
    return Program(Clock(4, 50, LONG_TICKS), bytes(wave))


def dense_flip() -> Program:
    wave = bytearray(DENSE_TICKS)
    for tick in range(DENSE_TICKS):
        wave[tick] = 0xFF if tick % 2 else 0x00
    # 首尾的异路脉冲，保证每路都有独立边沿且末拍不是整字节边界。
    wave[0] |= 0x01
    wave[1] &= 0xFE
    wave[DENSE_TICKS - 1] |= 0x80
    wave[DENSE_TICKS - 2] &= 0x7F
    return Program(Clock(DENSE_LANES, 5, DENSE_TICKS), bytes(wave))


def name_of(program: Program) -> str:
    if program.clock.ticks == LONG_TICKS:
        return "long-open"
    if program.clock.ticks == DENSE_TICKS and program.clock.lanes == DENSE_LANES:
        return "dense-flip"
    return "custom"
