"""换拍交接的确定性样件。

演示谱是两路 18 拍、源拍长 20 微秒（整段 360 微秒，换 30 微秒拍长后为
12 拍），源谱并开峰值 1。两次交接共用同一份谱，只改非触发边沿 e3（闸 0
复开，源拍 8）的迟到容差：

- 宽松交接：朴素最近拍取整让闸 0 的关与复开之间只剩 1 个目标拍暗隔，
  越过暗隔下限 2；求解器把复开推迟到拍 6，拉开到 2 拍，得到全谱合格成品。
- 收紧交接：复开容差窗被夹短，任何落点暗隔都不足 2 拍，无可交件，返回
  能定位到相关源边沿的阻断依据。

另有两类满规模样件用于 2 秒时限：8 路 65,536 拍（可行）与 512 条有
容差边沿的暗隔阻断件。

单调性说明：源谱本身并开峰值为 1 时，最近拍取整保持边沿先后次序，不会
凭空制造并开；换拍后真正会被取整越过的是同路复开的暗隔。这正是本演示
选用暗隔作为阻断规则的原因。
"""
from .codec import encode
from .geometry import Clock
from .program import Program

SOURCE_TICK_US = 20
TARGET_TICK_US = 30
DEMO_TICKS = 18
DEMO_PARALLEL = 1
DEMO_DARK = 2

# (lane, lo, hi) 半开开区间，按源拍号。闸 0 开两段，第一段在源拍 3 关、
# 源拍 4 即复开，源暗隔仅 1 拍；闸 1 在另一条路上，两路从不重叠。
DEMO_SPANS = ((0, 0, 3), (1, 3, 4), (0, 4, 7), (1, 9, 11))


def demo_program():
    wave = bytearray(DEMO_TICKS)
    for lane, lo, hi in DEMO_SPANS:
        for tick in range(lo, hi):
            wave[tick] |= 1 << lane
    return Program(Clock(2, SOURCE_TICK_US, DEMO_TICKS), bytes(wave))


def demo_packet(version):
    return encode(demo_program(), version)


# 源边沿：e0 拍0 闸0开；e1 拍3 闸0关+闸1开；e2 拍4 闸1关+闸0复开；
# e3 拍7 闸0关；e4 拍9 闸1开；e5 拍11 闸1关。
# 触发边沿 e0、e4 落在 30 微秒拍格上（0、180 微秒），原样不动。
TRIGGERS = [0, 9]


def tolerances(relaxed: bool):
    # e2（源拍 4，80 微秒，掩码 3：闸 1 关 + 闸 0 复开）是两次交接唯一有
    # 区别的非触发边沿。闸 0 的关在 e1（源拍 3，60 微秒）固定到目标拍 2。
    # 收紧（迟到 0）时 e2 窗只含目标拍 2、3，复开与关之间最大暗隔 1 拍，
    # 不足下限 2，无解；放宽迟到到 40 微秒后窗含目标拍 4，暗隔恰为 2 拍。
    e2 = {"tick": 4, "early_us": 20, "late_us": 40} if relaxed else {"tick": 4, "early_us": 20, "late_us": 0}
    return [
        # e1（源拍 3，60 微秒）窗只含目标拍 2。
        {"tick": 3, "early_us": 20, "late_us": 20},
        e2,
        {"tick": 7, "early_us": 20, "late_us": 20},
        {"tick": 11, "early_us": 20, "late_us": 20},
    ]


def request_body(relaxed: bool, version: int = 1, probe: str = "full"):
    return {
        "target_tick_us": TARGET_TICK_US,
        "parallel": DEMO_PARALLEL,
        "dark": DEMO_DARK,
        "triggers": TRIGGERS,
        "tolerances": tolerances(relaxed),
        "version": version,
        "probe": probe,
    }


# ---- 满规模时限样件 -----------------------------------------------------

STRESS_TICKS = 65_536
# 65,535 源拍 × 20 微秒 = 1,310,700 微秒，能被 30 整除为 43,690 个目标拍。
STRESS_USABLE_TICKS = 65_535


def stress_program_feasible():
    """8 路满拍谱：每路错峰短脉冲，全部边沿带容差，存在合格放法。"""
    ticks = STRESS_USABLE_TICKS
    wave = bytearray(ticks)
    for lane in range(8):
        base = lane * 3
        for start in range(base, ticks - 6, 24):
            for tick in range(start, min(start + 3, ticks)):
                wave[tick] |= 1 << lane
    return Program(Clock(8, SOURCE_TICK_US, ticks), bytes(wave))


def stress_tolerances_feasible():
    program = stress_program_feasible()
    previous = 0
    ticks = []
    for tick, level in enumerate(program.wave):
        if level != previous:
            ticks.append(tick)
            previous = level
    return [{"tick": tick, "early_us": 20, "late_us": 20} for tick in ticks[:512]]


def stress_request_feasible(version):
    return {
        "target_tick_us": TARGET_TICK_US, "parallel": 2, "dark": 2,
        "triggers": [], "tolerances": stress_tolerances_feasible(),
        "version": version, "probe": "full",
    }


def stress_program_blocked():
    """单路贴边复开谱：恰有 512 条容差边沿，暗隔在任何落点都无法满足。

    前 512 条边沿走开 2 拍、闭 1 拍的贴边复开（源暗隔仅 1 拍），之后保持
    恒定电平不再翻转，因此整谱只有这 512 条边沿，全部带容差、无需触发件。
    """
    ticks = STRESS_USABLE_TICKS
    wave = bytearray(ticks)
    edge_ticks = []
    cursor = 0
    while cursor + 3 <= ticks and len(edge_ticks) < 512:
        wave[cursor] = 1
        wave[cursor + 1] = 1
        edge_ticks.extend((cursor, cursor + 2))
        cursor += 3
    # 贴边段结束后保持当前电平到谱末，不再产生新边沿。
    tail_level = wave[cursor - 1] if cursor else 0
    if tail_level:
        for tick in range(cursor, ticks):
            wave[tick] = 1
    return Program(Clock(1, SOURCE_TICK_US, ticks), bytes(wave)), edge_ticks[:512], []


def stress_request_blocked(version):
    _, edge_ticks, _ = stress_program_blocked()
    return {
        "target_tick_us": TARGET_TICK_US, "parallel": 1, "dark": 2,
        "triggers": [],
        "tolerances": [{"tick": tick, "early_us": 20, "late_us": 20} for tick in edge_ticks],
        "version": version, "probe": "full",
    }
