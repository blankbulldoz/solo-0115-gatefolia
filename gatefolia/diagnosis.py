"""内层拒收时随拒收详情附带的局部实据。

本模块只在包络（声明长度与 CRC-32）全部通过后才被调用；外层失败的拒收由
调用方保持无实据。所有结论只来自原件原始字节，拒收不写入存档。

- 边沿表（V1）：只引用坏记录之前连续验证通过的记录；坏边沿所在拍之后一律
  标未知，不凭坏边沿推断后续时拍。
- 位平面（V2）：出现未用尾位错误的整路待查；其余各路只有完整通过时才给
  出区间，区间对应位平面原始字节。
"""
from dataclasses import dataclass

from .faults import Rejected
from .geometry import Clock
from .limits import EDGE_BYTES, HEADER_BYTES, MAX_PACKET

# 接近输入上限的坏件，详情每路默认最多列出的证据区间数。
INTERVAL_LIMIT = 16
# 原件达到该字节占比即视为接近输入上限，开始限制详情规模。
NEAR_LIMIT_RATIO = 0.9
# 未接近上限时不截断详情（任何合法段数都少于该值）。
NO_LIMIT = MAX_PACKET


def near_limit(raw_length: int) -> bool:
    return raw_length >= int(MAX_PACKET * NEAR_LIMIT_RATIO)


def evidence_limit(raw_length: int) -> int:
    return INTERVAL_LIMIT if near_limit(raw_length) else NO_LIMIT


@dataclass(frozen=True, slots=True)
class Segment:
    """一段闸位恒定、可由原始字节核对的时拍区间 [start, end)。"""
    start: int
    end: int
    level: int
    evidence: tuple[int, int] | None  # 原件零基字节区间 [lo, hi)；起始全闭段无记录可引
    edge_tick: int | None

    def view(self):
        return {
            "tick_start": self.start,
            "tick_end": self.end,
            "open": bool(self.level),
            "byte_span": None if self.evidence is None else list(self.evidence),
            "edge_tick": self.edge_tick,
        }


@dataclass(slots=True)
class LaneEvidence:
    lane: int
    segments: list[Segment]
    total: int           # 不截断时该路应有的区间总数
    failed: bool         # True 表示该路整路待查（位平面尾位错误）
    verified_until: int | None
    unknown_from: int | None

    def view(self, limit):
        shown = self.segments[:limit]
        return {
            "lane": self.lane,
            "status": "unknown_lane" if self.failed else "verified_prefix",
            "verified_ticks": None if self.failed else [0, self.verified_until],
            "unknown_from_tick": self.unknown_from,
            "intervals": [segment.view() for segment in shown],
            "interval_total": self.total,
            "interval_returned": len(shown),
            "more_available": self.total > len(shown),
        }


class _CappedBuilder:
    """逐段收集，超过上限后只计数不保留，避免为近上限坏件建数十万对象。"""

    def __init__(self, cap):
        self.cap = cap
        self.segments: list[Segment] = []
        self.total = 0

    def add(self, segment: Segment):
        self.total += 1
        if len(self.segments) <= self.cap:  # 多留一个用于判断是否还有区间
            self.segments.append(segment)


def edge_evidence(clock: Clock, body: memoryview, good_records: int, limit: int):
    """按闸位汇总坏记录之前连续通过的边沿记录能核对到哪一拍。

    good_records 为已通过全部校验（拍号严格递增、在谱内、掩码有效）的连续
    记录条数；其后的字节一律不引用。最后一条好边沿只能核对其所在拍本身，
    再往后没有可信边沿，只能标未知。
    """
    ticks = []          # 各好记录拍号
    masks = [0]         # 各状态段的闸位掩码，首段为全闭
    mask = 0
    for index in range(good_records):
        offset = index * EDGE_BYTES
        tick = int.from_bytes(body[offset:offset + 4], "little")
        mask ^= body[offset + 4]
        ticks.append(tick)
        masks.append(mask)
    if good_records:
        verified_until = ticks[-1] + 1   # 最后好边沿所在拍可核对，其后未知
    else:
        verified_until = 0
    lanes = []
    for lane in range(clock.lanes):
        bit = 1 << lane
        builder = _CappedBuilder(limit)
        starts = [0, *ticks]
        ends = [*ticks, verified_until]
        for position, (start, end) in enumerate(zip(starts, ends)):
            if end <= start:
                continue
            level = 1 if masks[position] & bit else 0
            edge_tick = None if position == 0 else ticks[position - 1]
            evidence = None
            if position:
                lo = HEADER_BYTES + (position - 1) * EDGE_BYTES
                evidence = (lo, lo + EDGE_BYTES)
            builder.add(Segment(start, end, level, evidence, edge_tick))
        lanes.append(LaneEvidence(lane, builder.segments, builder.total, False,
                                  verified_until, verified_until))
    return _report(clock, 1, lanes, limit, verified_until, good_records * EDGE_BYTES)


def plane_evidence(clock: Clock, body: memoryview, failed_lanes: frozenset[int], limit: int):
    """位平面逐路核对：故障路整路待查，其余路完整通过并给出全谱区间。"""
    width = clock.plane_bytes
    lanes = []
    for lane in range(clock.lanes):
        base = lane * width
        if lane in failed_lanes:
            lanes.append(LaneEvidence(lane, [], 0, True, None, 0))
            continue
        builder = _CappedBuilder(limit)
        run_start = 0
        run_level = (body[base] & 1) if clock.ticks else 0
        for tick in range(1, clock.ticks):
            on = (body[base + tick // 8] >> (tick % 8)) & 1
            if on != run_level:
                builder.add(_plane_segment(base, run_start, tick, run_level))
                run_start, run_level = tick, on
        if clock.ticks:
            builder.add(_plane_segment(base, run_start, clock.ticks, run_level))
        lanes.append(LaneEvidence(lane, builder.segments, builder.total, False,
                                  clock.ticks, clock.ticks))
    return _report(clock, 2, lanes, limit,
                   None if failed_lanes else clock.ticks, len(body))


def _plane_segment(base, start, end, level):
    first_byte = base + start // 8
    last_byte = base + (end - 1) // 8
    return Segment(start, end, level,
                   (HEADER_BYTES + first_byte, HEADER_BYTES + last_byte + 1), None)


def _report(clock: Clock, version: int, lanes: list[LaneEvidence], limit: int,
            verified_until, body_bytes_covered: int):
    lane_views = [lane.view(limit) for lane in lanes]
    truncated = any(view["more_available"] for view in lane_views)
    return {
        "version": version,
        "scope": "inner_partial",
        "outer_checks": "length_and_crc_passed",
        "clock": clock.view(),
        "verified_ticks_until": verified_until,
        "unknown_from_tick": verified_until,
        "evidence_byte_span": [HEADER_BYTES, HEADER_BYTES + body_bytes_covered],
        "interval_limit": limit,
        "intervals_truncated": truncated,
        "more_intervals_available": truncated,
        "lanes": lane_views,
    }


def attach_exc(exc: Rejected, report: dict) -> Rejected:
    """把局部实据挂到拒收异常上；外层失败的异常不会走到这里。"""
    exc.evidence = report
    return exc
