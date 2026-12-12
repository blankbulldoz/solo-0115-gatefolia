"""异拍对读：在重复脉冲谱之间枚举可成立的拍点偏移。

两份谱节拍相同（同闸位、同单拍时长），但起点可能相差若干拍。重复脉冲会让
多个偏移在公共区上同样吻合，形成伪并列。本模块只依据两件都实际覆盖的重叠区
给出每个偏移的异拍比例，再由接班人提交的独立触发观察确认其中之一；落在任一
原件未观察区（空尾）的触发不能用于排除伪并列。
"""
from .faults import Rejected
from .program import Program

MAX_SPAN = 1024


def _lane_planes(wave: bytes, lanes: int):
    """把逐拍闸位掩码拆成每路一个大整数，第 i 位对应第 i 拍。"""
    planes = []
    for lane in range(lanes):
        bit = 1 << lane
        packed = 0
        for tick, level in enumerate(wave):
            if level & bit:
                packed |= 1 << tick
        planes.append(packed)
    return planes


def overlap_geometry(reference: Program, received: Program, shift: int):
    """返回公共区边界（参考件拍号）与两件各自的已观察/未观察区。

    对读约定 received[t] 对齐 reference[t - shift]，即 shift 为正时参考件
    起点领先；received 上的对应拍号为参考拍号加 shift。
    """
    n = reference.clock.ticks
    m = received.clock.ticks
    lo = max(0, -shift)
    hi = min(n, m - shift)
    return lo, hi, {
        "reference": {"observed": [lo, hi], "unobserved": [[0, lo], [hi, n]]},
        "received": {"observed": [lo + shift, hi + shift],
                     "unobserved": [[0, lo + shift], [hi + shift, m]]},
    }


def scan(reference: Program, received: Program, span: int, tolerance: float):
    if reference.clock.lanes != received.clock.lanes or reference.clock.tick_us != received.clock.tick_us:
        raise Rejected("incomparable", "异拍对读的闸位数与单拍时长须一致")
    if type(span) is not int or not 1 <= span <= MAX_SPAN:
        raise Rejected("span_limit", f"偏移搜索半径须为 1 至 {MAX_SPAN} 之间的整数")
    if type(tolerance) is not float or not 0.0 <= tolerance <= 1.0:
        raise Rejected("tolerance_limit", "异拍比例容差须为 0 至 1 之间的小数")
    lanes = reference.clock.lanes
    ref_planes = _lane_planes(reference.wave, lanes)
    rec_planes = _lane_planes(received.wave, lanes)
    candidates = []
    for shift in range(-span, span + 1):
        lo, hi, regions = overlap_geometry(reference, received, shift)
        overlap = hi - lo
        if overlap <= 0:
            continue
        window_mask = (1 << overlap) - 1
        by_lane = []
        any_difference = 0
        first = None
        for ref_plane, rec_plane in zip(ref_planes, rec_planes):
            delta = ((ref_plane >> lo) ^ (rec_plane >> (lo + shift))) & window_mask
            lane_changed = delta.bit_count()
            by_lane.append(lane_changed)
            if lane_changed:
                any_difference |= delta
                relative = (delta & -delta).bit_length() - 1
                tick = lo + relative
                if first is None or tick < first["tick"]:
                    first = {"tick": tick,
                             "reference": reference.wave[tick],
                             "received": received.wave[tick + shift]}
        changed_ticks = any_difference.bit_count()
        candidates.append({
            "shift": shift,
            "overlap": overlap,
            "overlap_region": regions,
            "changed_ticks": changed_ticks,
            "ratio": changed_ticks / overlap,
            "by_lane": by_lane,
            "first": first,
            "viable": changed_ticks / overlap <= tolerance,
        })
    return candidates


def _parse_trigger(trigger, index, reference: Program):
    if not isinstance(trigger, dict):
        raise Rejected("trigger_shape", "每条触发观察须为对象")
    tick = trigger.get("tick")
    mask = trigger.get("mask")
    if type(tick) is not int or not 0 <= tick < reference.clock.ticks:
        raise Rejected("trigger_tick", f"第 {index} 条触发的参考拍号不在原件内")
    if type(mask) is not int or not 0 <= mask <= reference.clock.active_bits:
        raise Rejected("trigger_mask", f"第 {index} 条触发的闸位掩码无效")
    return tick, mask


def align(reference: Program, received: Program, span: int, tolerance: float, triggers):
    if triggers is None:
        triggers = []
    if not isinstance(triggers, list):
        raise Rejected("trigger_required", "独立触发观察须为数组或留空")
    parsed = [_parse_trigger(item, index, reference) for index, item in enumerate(triggers)]
    candidates = scan(reference, received, span, tolerance)
    viable = [item for item in candidates if item["viable"]]
    evidence = []
    for index, (tick, mask) in enumerate(parsed):
        record = {
            "index": index, "tick": tick, "mask": mask,
            "reference_seen": reference.wave[tick] == mask,
            "matched": [], "conflicted": [], "outside": [],
        }
        for item in viable:
            shift = item["shift"]
            received_tick = tick + shift
            lo, hi = item["overlap_region"]["reference"]["observed"]
            if not lo <= tick < hi or not 0 <= received_tick < received.clock.ticks:
                record["outside"].append(shift)
            elif received.wave[received_tick] == mask:
                record["matched"].append(shift)
            else:
                record["conflicted"].append(shift)
        # 只有在公共区内真正比对过（至少对一个候选成立或冲突）的触发才能排除伪并列。
        record["usable"] = bool(record["matched"] or record["conflicted"])
        evidence.append(record)
    usable_evidence = [item for item in evidence if item["usable"]]
    surviving = [item for item in viable
                 if all(item["shift"] not in note["conflicted"] for note in usable_evidence)]
    corroborated = [item for item in surviving
                    if all(item["shift"] in note["matched"] for note in usable_evidence)]
    # 无触发或触发全部落在未观察区时不确认任何偏移。存在多个可成立候选时，只有
    # 公共区内的触发把候选真正筛剩唯一、且该幸存者与每条触发吻合，才确认偏移；
    # 唯一可成立候选则无须触发排除伪并列。
    confirmed = None
    if len(corroborated) == 1 and (len(viable) == 1 or len(surviving) < len(viable)):
        confirmed = corroborated[0]["shift"]
    return {
        "span": span,
        "tolerance": tolerance,
        "reference_ticks": reference.clock.ticks,
        "received_ticks": received.clock.ticks,
        "candidate_count": len(candidates),
        "viable_count": len(viable),
        "candidates": candidates,
        "triggers": evidence,
        "confirmed_shift": confirmed,
        "ambiguous": confirmed is None,
    }
