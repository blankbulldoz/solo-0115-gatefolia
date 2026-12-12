"""异拍对读演练所用的确定性重复脉冲谱。

两份谱使用同一节拍（同闸位、同单拍时长、同拍数），第二份是同一串有限脉冲整体
平移后的复本。周期脉冲使若干偏移在公共区上同样吻合，脉冲串两端的边界又让周期
倍数偏移只在容差内可成立，形成需要触发观察排除的伪并列。
"""
from .geometry import Clock
from .program import Program

REHEARSAL_LANES = 8
REHEARSAL_TICKS = 256
REHEARSAL_PERIOD = 16
REHEARSAL_HALF = 8
REHEARSAL_START = 16
REHEARSAL_PULSES = 12
REHEARSAL_SHIFT = 8
REHEARSAL_TOLERANCE = 0.10
REHEARSAL_SPAN = 24
BENCHMARK_TICKS = 65_536
BENCHMARK_SPAN = 128


def pulse_train(ticks, start, pulses, period=REHEARSAL_PERIOD, half=REHEARSAL_HALF,
                lanes=REHEARSAL_LANES):
    wave = bytearray(ticks)
    mask = (1 << lanes) - 1
    for index in range(pulses):
        lo = start + index * period
        for tick in range(lo, min(lo + half, ticks)):
            wave[tick] = mask
    return Program(Clock(lanes, 20, ticks), bytes(wave))


def rehearsal_pair():
    reference = pulse_train(REHEARSAL_TICKS, REHEARSAL_START, REHEARSAL_PULSES)
    received = pulse_train(REHEARSAL_TICKS, REHEARSAL_START + REHEARSAL_SHIFT, REHEARSAL_PULSES)
    return reference, received


def benchmark_pair():
    """8 路、65,536 拍的整段重复脉冲谱，含 257 个偏移的满候选标定场景。"""
    lanes = REHEARSAL_LANES
    mask = (1 << lanes) - 1
    period = 32
    wave = bytes(mask if tick % period < period // 2 else 0 for tick in range(BENCHMARK_TICKS))
    program = Program(Clock(lanes, 20, BENCHMARK_TICKS), wave)
    return program, program
