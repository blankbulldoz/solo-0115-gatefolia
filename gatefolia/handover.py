"""换拍出件：把源拍长的谱件重新落到目标拍长的拍格上。

源工位声明每条边沿的身份（源拍号与翻转掩码）。触发边沿必须原样落在
目标拍格上，非触发边沿可以在给定的微秒容差窗内提前或迟到。求解器在
这些窗口内寻找一个既满足严格边沿次序、又满足目标工位并开上限与最短
暗隔的落点；找不到时返回可追溯到源边沿的阻断依据。
"""
from dataclasses import dataclass, field

from .codec import decode, encode
from .contracts import binary
from .faults import Rejected
from .geometry import Clock
from .limits import EDGE_BYTES, HEADER_BYTES, MAX_TICKS
from .policy import Policy
from .program import Program
from .qualification import qualify

MAX_TOLERANCED = 512
PROBES = ("full", "triggers", "nearest")


class HandoverBlocked(Rejected):
    """无可行放法；block 是可独立读回、能定位到源边沿的阻断依据。"""

    def __init__(self, block):
        super().__init__(block["code"], block["message"], status=422)
        self.block = block


@dataclass(slots=True)
class EdgeSpec:
    order: int
    tick: int
    mask: int
    trigger: bool = True
    early_us: int = 0
    late_us: int = 0
    locator: dict = field(default_factory=dict)
    lo: int = 0
    hi: int = 0
    domain: list = field(default_factory=list)


def source_edges(program: Program, version: int):
    """从已查验原件抽取逐条边沿，同时给出可回到原件的定位坐标。"""
    wave = program.wave
    clock = program.clock
    previous = 0
    order = 0
    for tick in range(clock.ticks):
        level = wave[tick]
        if level == previous:
            continue
        mask = level ^ previous
        if version == 1:
            locator = {
                "format": "edge-table", "record_index": order,
                "byte_offset": HEADER_BYTES + order * EDGE_BYTES,
                "tick_field_offset": HEADER_BYTES + order * EDGE_BYTES,
            }
        else:
            changed = [lane for lane in range(clock.lanes) if mask >> lane & 1]
            locator = {
                "format": "bit-plane", "source_tick": tick, "changed_lanes": changed,
                "plane_offsets": [HEADER_BYTES + lane * clock.plane_bytes + tick // 8 for lane in changed],
            }
        yield EdgeSpec(order, tick, mask, True, 0, 0, locator)
        previous = level
        order += 1


def edge_ref(spec: EdgeSpec, source_tick_us: int):
    return {"order": spec.order, "source_tick": spec.tick,
            "time_us": spec.tick * source_tick_us, "mask": spec.mask, "locator": spec.locator}


def _integer(container, key, label):
    value = container.get(key)
    if type(value) is not int:
        raise Rejected("handover_input", f"{label}须填写整数")
    return value


def _apply_declarations(specs, triggers, tolerances):
    by_tick = {spec.tick: spec for spec in specs}
    trigger_ticks = set()
    if triggers is not None:
        if not isinstance(triggers, list):
            raise Rejected("handover_input", "触发边沿须为拍号列表")
        for tick in triggers:
            if type(tick) is not int or tick not in by_tick:
                raise Rejected("handover_input", f"触发拍号 {tick} 上没有边沿")
            if tick in trigger_ticks:
                raise Rejected("handover_input", f"触发拍号 {tick} 重复声明")
            trigger_ticks.add(tick)
            by_tick[tick].trigger = True
    if tolerances is not None:
        if not isinstance(tolerances, list):
            raise Rejected("handover_input", "容差声明须为列表")
        if len(tolerances) > MAX_TOLERANCED:
            raise Rejected("handover_capacity", f"有容差边沿最多 {MAX_TOLERANCED} 条", status=413)
        seen = set()
        for item in tolerances:
            if not isinstance(item, dict):
                raise Rejected("handover_input", "每条容差声明须为对象")
            tick = _integer(item, "tick", "容差边沿拍号")
            if tick not in by_tick:
                raise Rejected("handover_input", f"容差拍号 {tick} 上没有边沿")
            if tick in seen:
                raise Rejected("handover_input", f"拍号 {tick} 的容差重复声明")
            if tick in trigger_ticks:
                raise Rejected("handover_input", f"拍号 {tick} 不能既是触发边沿又带容差")
            seen.add(tick)
            early = _integer(item, "early_us", "提前容差")
            late = _integer(item, "late_us", "迟到容差")
            if early < 0 or late < 0:
                raise Rejected("handover_input", "容差不能为负")
            spec = by_tick[tick]
            spec.trigger = False
            spec.early_us, spec.late_us = early, late


def prepare(raw: bytes, data: dict):
    """解析原件与换拍申请，完成域计算与一元/次序阻断检查。"""
    intake = decode(raw)
    clock = intake.program.clock
    target_us = _integer(data, "target_tick_us", "目标单拍时长")
    if target_us <= clock.tick_us:
        raise Rejected("handover_geometry", "目标拍长须长于源拍长")
    duration_us = clock.ticks * clock.tick_us
    if duration_us % target_us:
        raise Rejected(
            "handover_geometry",
            f"整段时长 {duration_us} 微秒不能被目标拍长 {target_us} 微秒整除，整段时长无法原样保留")
    target_ticks = duration_us // target_us
    if target_ticks > MAX_TICKS:
        raise Rejected("handover_geometry", "换拍后总拍数超出谱件上限")
    target_clock = Clock(clock.lanes, target_us, target_ticks)
    policy = Policy(_integer(data, "parallel", "同时开启数"), _integer(data, "dark", "最短暗隔"))
    policy.validate(target_clock)
    probe = data.get("probe", "full")
    if probe not in PROBES:
        raise Rejected("handover_input", "未知的换拍查询方式")

    specs = list(source_edges(intake.program, intake.version))
    _apply_declarations(specs, data.get("triggers"), data.get("tolerances"))

    for spec in specs:
        time_us = spec.tick * clock.tick_us
        if spec.trigger:
            if time_us % target_us:
                raise HandoverBlocked({
                    "code": "trigger_off_grid",
                    "message": f"触发边沿在 {time_us} 微秒，未落在 {target_us} 微秒拍格上，触发边沿必须原样",
                    "edges": [edge_ref(spec, clock.tick_us)],
                    "time_us": time_us, "target_tick_us": target_us})
            spec.lo = spec.hi = time_us // target_us
            spec.domain = [spec.lo]
        else:
            earliest = max(0, time_us - spec.early_us)
            latest = min(duration_us, time_us + spec.late_us)
            lo_tick = (earliest + target_us - 1) // target_us
            hi_tick = min(latest // target_us, target_ticks - 1)
            if lo_tick > hi_tick:
                raise HandoverBlocked({
                    "code": "window_empty",
                    "message": f"源拍 {spec.tick}（{time_us} 微秒）的容差窗内没有目标拍格",
                    "edges": [edge_ref(spec, clock.tick_us)],
                    "time_us": time_us, "window_us": [earliest, latest], "target_tick_us": target_us})
            spec.lo, spec.hi = lo_tick, hi_tick
            spec.domain = list(range(lo_tick, hi_tick + 1))

    # 次序可行性传播：相邻边沿只需存在严格递增的可选拍。下界非严格前推、
    # 上界非严格后拉；真正的严格递增在求解器选拍时保证。
    floor_tick = 0
    for spec in specs:
        spec.lo = max(spec.lo, floor_tick)
        floor_tick = spec.lo
    ceiling = target_ticks - 1
    for spec in reversed(specs):
        spec.hi = min(spec.hi, ceiling)
        ceiling = spec.hi
    for spec in specs:
        spec.domain = [tick for tick in spec.domain if spec.lo <= tick <= spec.hi]
        if not spec.domain:
            raise HandoverBlocked({
                "code": "order_conflict",
                "message": f"源拍 {spec.tick} 的容差窗与相邻边沿的严格次序冲突，窗内目标拍均被占",
                "edges": [edge_ref(spec, clock.tick_us)]})
    return intake, specs, target_clock, policy, probe


def nearest_tick(spec: EdgeSpec, source_time_us: int, target_us: int):
    """最近拍取整：独立于求解器的朴素策略，只在容差窗内取最近拍，
    不做次序避让，因此相邻边沿可能撞拍并越过并开限制。"""
    base = source_time_us // target_us
    tick = base if source_time_us - base * target_us <= target_us // 2 else base + 1
    return min(max(tick, spec.lo), spec.hi)


def build_wave(assignment, specs, target_clock):
    wave = bytearray(target_clock.ticks)
    mask = 0
    cursor = 0
    for spec, tick in zip(specs, assignment):
        if tick > cursor:
            wave[cursor:tick] = bytes((mask,)) * (tick - cursor)
            cursor = tick
        mask ^= spec.mask
    wave[cursor:] = bytes((mask,)) * (target_clock.ticks - cursor)
    return bytes(wave)


def search(specs, source_us, target_clock, policy):
    """显式栈 DFS，按源边沿次序逐条选目标拍。

    同拍相邻边沿在拍组边界一次性结算：并开看组后掩码，暗隔只在某一路
    由闭转开、且与上次关闭之间的拍数不足时触发，因此同拍先关后开合法。
    """
    lanes = target_clock.lanes
    target_us = target_clock.tick_us
    dark, parallel = policy.dark, policy.parallel

    mask = 0
    last_close = [None] * lanes
    assignment = [-1] * len(specs)
    # 栈帧：(边沿索引, 剩余候选列表, 入帧前 (mask, last_close 快照))
    stack = []

    def ordered_domain(index):
        spec = specs[index]
        lower = assignment[index - 1] if index > 0 else -1
        ranked = sorted(spec.domain, key=lambda tick: (abs(tick * target_us - source_us[index]), tick))
        # 边沿目标拍严格递增：必须晚于前一条已分配边沿。
        return [tick for tick in ranked if tick > lower]

    index = 0
    pending = ordered_domain(0)
    while True:
        if not pending:
            if not stack:
                return None
            index, pending, shot = stack.pop()
            mask, last_close = shot[0], shot[1].copy()
            assignment[index] = -1
            continue
        tick = pending.pop(0)
        merged = specs[index].mask
        new_mask = mask ^ merged
        fault = None
        for lane in range(lanes):
            bit = 1 << lane
            if not (mask & bit) and (new_mask & bit) and last_close[lane] is not None:
                gap = tick - last_close[lane]
                if gap < dark:
                    fault = {"rule": "dark", "tick": tick, "lane": lane, "observed": gap,
                             "limit": dark, "previous_close": last_close[lane]}
                    break
        if fault is None and new_mask.bit_count() > parallel:
            fault = {"rule": "parallel", "tick": tick, "observed": new_mask.bit_count(), "limit": parallel}
        if fault is not None:
            continue
        stack.append((index, pending, (mask, last_close.copy())))
        for lane in range(lanes):
            bit = 1 << lane
            if mask & bit and not (new_mask & bit):
                last_close[lane] = tick
        mask = new_mask
        assignment[index] = tick
        index += 1
        if index == len(specs):
            return assignment.copy()
        pending = ordered_domain(index)


def diagnose(specs, source_us, source_tick_us, target_us, target_clock, policy):
    """无解时给出能定位到源边沿的首处阻断依据。

    先按最近拍取整复算；若朴素取整也查不出（窗口把取整夹到了另一处），
    则直接在各边沿的容差域上求暗隔/并开的最佳可达值，证明约束无法满足。
    """
    assignment = [nearest_tick(spec, source_us[i], target_us) for i, spec in enumerate(specs)]
    program = Program(target_clock, build_wave(assignment, specs, target_clock))
    first = qualify(program, policy)["first"]
    if first is not None:
        return _block_from_first(specs, source_us, source_tick_us, assignment, first, policy)
    return _exhaustive_block(specs, source_tick_us, target_clock, policy)


def _block_from_first(specs, source_us, source_tick_us, assignment, first, policy):
    tick = first["tick"]
    involved = [i for i, placed in enumerate(assignment) if placed == tick]
    if first["rule"] == "parallel":
        return {"code": "parallel_blocked",
                "message": (f"最近拍取整在目标拍 {tick} 出现 {first['observed']} 路并开，"
                            f"超过上限 {policy.parallel}，相关边沿容差窗内没有可避让的目标拍"),
                "edges": [edge_ref(specs[i], source_tick_us) for i in involved],
                "target_tick": tick, **first}
    lane = first["lane"]
    picked = [i for i in involved if specs[i].mask >> lane & 1] or involved
    return {"code": "dark_blocked",
            "message": (f"最近拍取整在目标拍 {tick} 使闸 {lane} 的暗隔只有 {first['observed']} 拍，"
                        f"短于下限 {policy.dark}，相关边沿容差窗内没有可拉开的目标拍"),
            "edges": [edge_ref(specs[i], source_tick_us) for i in picked],
            "target_tick": tick, **first}


def _exhaustive_block(specs, source_tick_us, target_clock, policy):
    """在容差域上求每路复开能达到的最大暗隔，定位仍不足的那对源边沿。"""
    lanes = target_clock.lanes
    # 记录每路每次关闭、复开对应的边沿索引，域内取最佳（关尽量早、复开尽量晚）。
    state_mask = 0
    last_close_domain = {}
    for index, spec in enumerate(specs):
        for lane in range(lanes):
            bit = 1 << lane
            before, after = state_mask & bit, (state_mask ^ spec.mask) & bit
            if before and not after:
                last_close_domain[lane] = (index, min(spec.domain))
            elif not before and after and lane in last_close_domain:
                close_index, close_earliest = last_close_domain[lane]
                reopen_latest = max(spec.domain)
                best_gap = reopen_latest - close_earliest
                if best_gap < policy.dark:
                    return {
                        "code": "dark_blocked",
                        "message": (f"闸 {lane} 复开边沿在容差窗内最晚只能到目标拍 {reopen_latest}，"
                                    f"与其关闭边沿最早目标拍 {close_earliest} 之间暗隔最多 {best_gap} 拍，"
                                    f"短于下限 {policy.dark}，窗内无可行落点"),
                        "edges": [edge_ref(specs[close_index], source_tick_us),
                                  edge_ref(specs[index], source_tick_us)],
                        "lane": lane, "best_achievable_gap": best_gap, "limit": policy.dark,
                        "close_earliest_tick": close_earliest, "reopen_latest_tick": reopen_latest}
        state_mask ^= spec.mask
    return {"code": "no_placement",
            "message": "容差窗内不存在满足严格次序、并开与暗隔的落点",
            "edges": [edge_ref(spec, source_tick_us) for spec in specs if not spec.trigger]}


def handover(raw: bytes, data: dict):
    intake, specs, target_clock, policy, probe = prepare(raw, data)
    source_tick_us = intake.program.clock.tick_us
    source_us = [spec.tick * source_tick_us for spec in specs]
    target_us = target_clock.tick_us

    trigger_view = [{
        "order": spec.order, "source_tick": spec.tick, "time_us": source_us[i],
        "target_tick": spec.lo, "target_time_us": spec.lo * target_us,
        "mask": spec.mask, "locator": spec.locator,
    } for i, spec in enumerate(specs) if spec.trigger]

    if probe == "triggers":
        return {"probe": "triggers", "source": intake.view(),
                "target_clock": target_clock.view(), "triggers": trigger_view}

    if probe == "nearest":
        assignment = [nearest_tick(spec, source_us[i], target_us) for i, spec in enumerate(specs)]
    else:
        assignment = search(specs, source_us, target_clock, policy)
        if assignment is None:
            raise HandoverBlocked(diagnose(specs, source_us, source_tick_us, target_us, target_clock, policy))

    target_program = Program(target_clock, build_wave(assignment, specs, target_clock))
    qualification_view = qualify(target_program, policy)
    target_version = data.get("version", intake.version)
    if type(target_version) is not int or target_version not in (1, 2):
        raise Rejected("version", "目标格式只支持第一代或第二代")
    artifact = encode(target_program, target_version)
    reread = decode(artifact)
    if reread.program.wave != target_program.wave or reread.program.clock != target_clock:
        raise Rejected("handover_round_trip", "成品复读不一致，未发制件", status=500)
    # 正式出件必须全谱合格；nearest 探针只是演示朴素取整越界，允许带不合格结果。
    if probe == "full" and not qualification_view["passed"]:
        raise Rejected("handover_round_trip", "成品未通过目标工位资格核验，未发制件", status=500)

    moves = [{
        "order": spec.order, "source_tick": spec.tick, "source_time_us": source_us[i],
        "target_tick": assignment[i], "target_time_us": assignment[i] * target_us,
        "delta_us": assignment[i] * target_us - source_us[i], "mask": spec.mask,
        "trigger": spec.trigger, "moved": assignment[i] * target_us != source_us[i],
        "tolerance_us": None if spec.trigger else [spec.early_us, spec.late_us],
        "locator": spec.locator,
    } for i, spec in enumerate(specs)]

    response = {
        "probe": probe, "packet": binary(artifact), "version": target_version,
        "source": intake.view(), "target_clock": target_clock.view(),
        "duration_us": target_clock.ticks * target_us, "policy": policy.view(),
        "qualification": qualification_view, "triggers": trigger_view,
        "moves": moves, "blocked": False,
    }
    if probe == "nearest":
        response["nearest_qualification"] = qualification_view
        response["nearest_passes"] = qualification_view["passed"]
    return response
