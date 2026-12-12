"""Join two decoded waveforms at one fully closed tick.

The first program owns the half-open interval ``[0, k)`` and the second owns
``[k, ticks)``.  The seam is only admissible when both originals are fully
closed at ``k - 1`` and at ``k``.  With that guarantee no open span is cut by
the seam, so each side keeps its own internal close/reopen gaps and the only
new gap is the cross-seam one between a lane's last close on the left and its
first open on the right.  ``qualify`` then judges the assembled program as one
record, which includes that cross-seam gap.

Candidates are examined from the low end of the requested interval so the
first success is the earliest admissible splice point.  Prefix validity and
per-lane close/open tables are precomputed, so a full-range scan over 65,536
ticks stays O(ticks) per lane and well inside the station's budget.
"""
from dataclasses import dataclass

from .faults import Rejected
from .policy import Policy
from .program import Program
from .qualification import qualify
from .runs import open_spans

DARK_NOTE = (
    "暗隔只计同一闸位两次实测开启之间的关闭拍。左侧 [0,k) 与右侧 [k,总拍数) 各保留"
    "自身内部暗隔；接缝处若同一闸位左侧有开段、右侧也有开段，则左侧最后一闭点与右侧"
    "第一开点连成一段跨接缝暗隔，计入整段成品的最短暗隔。只有一侧有开段时不成复开，"
    "谱首之前和谱尾之后没有实测开启，均不计入。"
)


@dataclass(frozen=True, slots=True)
class Splice:
    program: Program
    tick: int
    seam: dict
    qualification: dict


def _rank(finding):
    return (finding["tick"], -1 if finding["rule"] == "parallel" else finding.get("lane", -1))


def _better(current, candidate):
    if current is None or _rank(candidate) < _rank(current):
        return candidate
    return current


def _not_spliced(finding: dict, examined: int, conditions=None):
    rule = finding["rule"]
    if rule == "seam_closed":
        message = "候选区间内没有换点前一拍与当拍都全闭的位置，未制件"
    elif rule == "parallel":
        message = f"第 {finding['tick']} 拍并开 {finding['observed']} 路，超过并开限制，未制件"
    else:
        where = "接缝处" if finding.get("seam") else f"第 {finding['tick']} 拍"
        message = (f"{where}闸 {finding['lane']} 暗隔仅 {finding['observed']} 拍，"
                   "低于最短暗隔，未制件")
    details = {"rule": rule, "examined": examined, **finding}
    if conditions is not None:
        details["conditions"] = conditions
    return Rejected("not_spliced", message + "；制件与接缝记录均未生成",
                    status=422, details=details)


def _before(ticks, positions):
    marks = bytearray(ticks + 1)
    for position in positions:
        marks[position] = 1
    table = bytearray(ticks + 1)
    running = 0
    for tick in range(ticks + 1):
        table[tick] = running
        running |= marks[tick]
    return table


def _next_of(ticks, positions):
    table = [ticks + 1] * (ticks + 1)
    index = len(positions) - 1
    for tick in range(ticks, -1, -1):
        while index >= 0 and positions[index] >= tick:
            index -= 1
        table[tick] = positions[index + 1] if index + 1 < len(positions) else ticks + 1
    return table


def _surviving_dark(ticks, findings):
    """Index of the earliest right-side gap still present for each seam."""
    table = [len(findings)] * (ticks + 1)
    earliest = {}
    for index, item in enumerate(findings):
        earliest.setdefault(item["previous_close"], index)
    running = len(findings)
    for tick in range(ticks, -1, -1):
        position = earliest.get(tick)
        if position is not None and position < running:
            running = position
        table[tick] = running
    return table


def _previous_closes(spans, ticks):
    table = [-1] * (ticks + 1)
    index = 0
    last = -1
    for tick in range(ticks + 1):
        while index < len(spans) and spans[index][1] <= tick:
            last = spans[index][1]
            index += 1
        table[tick] = last
    return table


def _next_opens(spans, ticks):
    table = [ticks + 1] * (ticks + 1)
    index = len(spans) - 1
    value = ticks + 1
    for tick in range(ticks, -1, -1):
        while index >= 0 and spans[index][0] >= tick:
            value = spans[index][0]
            index -= 1
        table[tick] = value
    return table


def _lane_spans(program: Program):
    return [list(open_spans(program, lane, 0, program.clock.ticks))
            for lane in range(program.clock.lanes)]


def _parallel_ticks(wave: bytes, limit: int):
    return [tick for tick, mask in enumerate(wave) if mask.bit_count() > limit]


def _dark_gaps(lane_spans, dark: int):
    findings = []
    for lane, spans in enumerate(lane_spans):
        for (_, previous_close), (start, _) in zip(spans, spans[1:]):
            gap = start - previous_close
            if gap < dark:
                findings.append({"rule": "dark", "tick": start, "lane": lane,
                                 "previous_close": previous_close, "observed": gap})
    findings.sort(key=lambda item: (item["tick"], item["lane"]))
    return findings


def _seam_lanes(previous, following, ticks, dark):
    rows = []
    for lane in range(len(previous)):
        closed_at = previous[lane][ticks]
        opened_at = following[lane][ticks]
        counted = closed_at >= 0 and opened_at <= ticks
        gap = opened_at - closed_at if counted else None
        rows.append({"lane": lane, "previous_close": None if closed_at < 0 else closed_at,
                     "next_open": None if opened_at > ticks else opened_at,
                     "gap": gap, "counted": counted,
                     "meets_minimum": gap is None or gap >= dark})
    return rows


def splice(left: Program, right: Program, start: int, end: int,
           policy: Policy) -> Splice:
    if left.clock != right.clock:
        raise Rejected("incomparable", "接缝的两份原件须有相同的拍长、总拍数与闸位数")
    policy.validate(left.clock)
    ticks = left.clock.ticks
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= ticks:
        raise Rejected("window_bounds", "候选区间须在谱内且至少包含一拍")

    low, high = max(start, 1), min(end, ticks)
    if low >= high:
        raise _not_spliced({"rule": "seam_closed"}, 0)

    lhs, rhs = left.wave, right.wave
    lanes = left.clock.lanes
    left_spans = _lane_spans(left)
    right_spans = _lane_spans(right)
    left_parallel = _parallel_ticks(lhs, policy.parallel)
    right_parallel = _parallel_ticks(rhs, policy.parallel)
    left_dark = _dark_gaps(left_spans, policy.dark)
    right_dark = _dark_gaps(right_spans, policy.dark)

    parallel_before = _before(ticks, left_parallel)
    dark_before = _before(ticks, [item["tick"] for item in left_dark])
    # A right-side gap survives only once the seam is at or past the closed
    # end of its earlier run; before that the gap is replaced by the
    # cross-seam gap.
    right_dark_at = _surviving_dark(ticks, right_dark)

    previous = [_previous_closes(spans, ticks) for spans in left_spans]
    following = [_next_opens(spans, ticks) for spans in right_spans]

    examined = 0
    first_failure = None
    conditions = {}
    right_parallel_at = _next_of(ticks, right_parallel)
    for tick in range(low, high):
        if lhs[tick - 1] or lhs[tick] or rhs[tick - 1] or rhs[tick]:
            continue
        examined += 1
        finding = None
        if parallel_before[tick]:
            bad = left_parallel[0]
            finding = _better(finding, {"rule": "parallel", "tick": bad,
                                        "observed": lhs[bad].bit_count()})
        if dark_before[tick]:
            finding = _better(finding, left_dark[0])
        bad = right_parallel_at[tick]
        if bad <= ticks:
            finding = _better(finding, {"rule": "parallel", "tick": bad,
                                        "observed": rhs[bad].bit_count()})
        position = right_dark_at[tick]
        if position < len(right_dark):
            finding = _better(finding, right_dark[position])
        for lane in range(lanes):
            closed_at = previous[lane][tick]
            if closed_at < 0:
                continue
            opened_at = following[lane][tick]
            if opened_at > ticks:
                continue
            gap = opened_at - closed_at
            if gap < policy.dark:
                finding = _better(finding, {"rule": "dark", "tick": opened_at, "lane": lane,
                                            "previous_close": closed_at, "observed": gap,
                                            "seam": True})
        if finding is not None:
            first_failure = _better(first_failure, finding)
            conditions.setdefault(finding["rule"], finding)
            continue

        wave = lhs[:tick] + rhs[tick:]
        program = Program(left.clock, wave)
        result = qualify(program, policy)
        if not result["passed"]:
            raise Rejected("internal_splice", "接缝预检与整段资格不一致，未制件", status=500)
        lane_rows = _seam_lanes(previous, following, tick, policy.dark)
        seam = {
            "tick": tick,
            "candidates": {"start": low, "end": high, "examined": examined},
            "closed_ticks": [
                {"tick": tick - 1, "role": "换点前一拍", "left_mask": lhs[tick - 1],
                 "right_mask": rhs[tick - 1], "output_mask": lhs[tick - 1]},
                {"tick": tick, "role": "换点当拍", "left_mask": lhs[tick],
                 "right_mask": rhs[tick], "output_mask": rhs[tick]},
            ],
            "dark": {"rule": DARK_NOTE,
                     "minimum_dark": result["minimum_dark"],
                     "seam_reopens": [row for row in lane_rows if row["counted"]],
                     "lanes": lane_rows},
        }
        return Splice(program, tick, seam, result)

    if examined == 0:
        raise _not_spliced({"rule": "seam_closed"}, 0)
    raise _not_spliced(first_failure, examined, list(conditions.values()))
