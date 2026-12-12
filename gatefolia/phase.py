"""One-beat lane timing uncertainty for qualification.

Every lane may sit one beat early, on time, or one beat late relative to the
reference clock.  All edges of one lane shift together, the reference spectrum
is closed outside its own beats, and each lane shift is independent.  Every
allowed combination of lane offsets is judged on the complete shifted
waveform: an opening pushed across a spectrum border still exists and is
reported as an extension, and the unshifted beats outside the original
spectrum stay closed.
"""
from hashlib import sha256
from itertools import product

from .faults import Rejected
from .policy import Policy
from .program import Program
from .runs import open_spans

VALUES = (-1, 0, 1)
LABELS = {"signable": "可签收", "pending": "待复验", "must-violate": "必违规"}
ORDER = "闸位从 0 起升序；每路依次取 -1（提前一拍）、0（准时）、+1（滞后一拍）；按字典序枚举全部组合"
CANONICAL = ("每组合一行：偏移用逗号连接|首违规规则|首违规实际拍位|首违规闸位（并开留空），"
             "末尾换行；按枚举顺序连接后取 SHA-256")


def validate_offsets(value, lanes):
    if not isinstance(value, list) or len(value) != lanes:
        raise Rejected("phase_offsets", "偏移须按闸位逐路给出")
    for item in value:
        if type(item) is not int or item not in VALUES:
            raise Rejected("phase_offsets", "每路偏移只能是提前一拍、准时或滞后一拍")
    return tuple(value)


def _domain(ticks):
    return (1 << (ticks + 2)) - 1


def _shift(mask, offset, domain):
    if offset < 0:
        return (mask >> -offset) & domain
    if offset > 0:
        return (mask << offset) & domain
    return mask


def _count_planes(masks, domain):
    """Four bit planes of the per-beat number of open lanes."""
    planes = [0, 0, 0, 0]
    for mask in masks:
        carry = mask & domain
        for bit in range(4):
            if not carry:
                break
            fresh = planes[bit] & carry
            planes[bit] ^= carry
            carry = fresh
    return planes


def _above(planes, limit, domain):
    """Beats whose simultaneous open count is strictly greater than ``limit``."""
    equal = domain
    greater = 0
    for bit in (3, 2, 1, 0):
        plane = planes[bit]
        if (limit >> bit) & 1:
            equal &= plane
        else:
            greater |= equal & plane
            equal &= ~plane
    return greater & domain


def _count_at(planes, position):
    return sum(((plane >> position) & 1) << bit for bit, plane in enumerate(planes))


def _lowest(mask):
    return (mask & -mask).bit_length() - 1


def _peak(planes, lanes, domain):
    for count in range(lanes, 0, -1):
        if _above(planes, count - 1, domain):
            return count
    return 0


class Context:
    """Per-program lane masks, dark-gap facts and border extensions."""

    def __init__(self, program: Program, policy: Policy):
        policy.validate(program.clock)
        self.program = program
        self.policy = policy
        self.lanes = program.clock.lanes
        self.ticks = program.clock.ticks
        self.domain = _domain(self.ticks)
        self.masks = []
        self.min_dark = []
        self.dark_first = []
        self.extensions = []
        for lane in range(self.lanes):
            base = self._base(lane)
            self.masks.append(tuple(_shift(base, value, self.domain) for value in VALUES))
            spans = list(open_spans(program, lane, 0, self.ticks))
            gaps = [(start, start - previous) for (_, previous), (start, _) in zip(spans, spans[1:])]
            self.min_dark.append(min((gap for _, gap in gaps), default=None))
            offending = next(((start, gap, start - gap) for start, gap in gaps if gap < policy.dark), None)
            self.dark_first.append(None if offending is None else {
                "rule": "dark", "tick": offending[0], "lane": lane,
                "previous_close": offending[2], "observed": offending[1],
            })
            self.extensions.append(tuple(self._extend(lane, value, spans) for value in VALUES))

    def _base(self, lane):
        """Bit position p stands for absolute beat p - 1, so beats -1 and T fit."""
        bit = 1 << lane
        packed = bytearray((self.ticks + 7) // 8)
        for tick, level in enumerate(self.program.wave):
            if level & bit:
                packed[tick >> 3] |= 1 << (tick & 7)
        return int.from_bytes(packed, "little") << 1

    def _extend(self, lane, offset, spans):
        found = []
        if not offset:
            return found
        for lo, hi in spans:
            start, end = lo + offset, hi + offset
            if start < 0:
                found.append({"lane": lane, "offset": offset, "span": [start, end], "outside": [start, 0]})
            elif end > self.ticks:
                found.append({"lane": lane, "offset": offset, "span": [start, end],
                              "outside": [self.ticks, end]})
        return found

    def chosen(self, offsets):
        return tuple(lane_masks[value + 1] for lane_masks, value in zip(self.masks, offsets))

    def first_failure(self, masks, offsets):
        planes = _count_planes(masks, self.domain)
        exceeded = _above(planes, self.policy.parallel, self.domain)
        candidates = []
        if exceeded:
            position = _lowest(exceeded)
            candidates.append({"rule": "parallel", "tick": position - 1,
                               "observed": _count_at(planes, position),
                               "lanes": [lane for lane, mask in enumerate(masks) if (mask >> position) & 1]})
        for lane, template in enumerate(self.dark_first):
            if template is not None:
                candidates.append({**template, "tick": template["tick"] + offsets[lane],
                                   "previous_close": template["previous_close"] + offsets[lane]})
        return min(candidates, key=lambda item: (item["tick"], item.get("lane", -1)), default=None)

    def detail(self, offsets):
        offsets = tuple(offsets)
        masks = self.chosen(offsets)
        planes = _count_planes(masks, self.domain)
        first = self.first_failure(masks, offsets)
        gaps = [gap for gap in self.min_dark if gap is not None]
        extensions = [item for lane, value in enumerate(offsets)
                      for item in self.extensions[lane][value + 1]]
        return {"offsets": list(offsets), "passed": first is None,
                "peak_parallel": _peak(planes, self.lanes, self.domain),
                "minimum_dark": min(gaps, default=None), "first": first,
                "extensions": extensions}


def _line(offsets, first):
    lead = ",".join(map(str, offsets))
    if first is None:
        return lead + "|pass||\n"
    return lead + f"|{first['rule']}|{first['tick']}|{first.get('lane', '')}\n"


def _witness(kind, context, offsets):
    body = context.detail(offsets)
    return {"kind": kind, **body,
            "request": {"offsets": list(offsets), "parallel": context.policy.parallel,
                        "dark": context.policy.dark}}


def report(program: Program, policy: Policy):
    """Enumerate every allowed offset combination and classify the outcome."""
    context = Context(program, policy)
    domain, parallel, lanes = context.domain, policy.parallel, context.lanes
    digest = sha256()
    passing = violating = 0
    rules = {"parallel": 0, "dark": 0}
    tick_lo = tick_hi = None
    first_pass = first_fail = last_fail = None
    masks_at = context.masks
    for offsets in product(VALUES, repeat=lanes):
        masks = tuple(table[value + 1] for table, value in zip(masks_at, offsets))
        planes = _count_planes(masks, domain)
        exceeded = _above(planes, parallel, domain)
        candidates = []
        if exceeded:
            candidates.append((_lowest(exceeded) - 1, -1, "parallel"))
        for lane, value in enumerate(offsets):
            template = context.dark_first[lane]
            if template is not None:
                candidates.append((template["tick"] + value, lane, "dark"))
        first = min(candidates, default=None)
        if first is None:
            record = None
        elif first[2] == "dark":
            record = {"rule": "dark", "tick": first[0], "lane": first[1]}
        else:
            record = {"rule": "parallel", "tick": first[0]}
        digest.update(_line(offsets, record).encode("ascii"))
        if first is None:
            passing += 1
            if first_pass is None:
                first_pass = offsets
        else:
            violating += 1
            rules[first[2]] += 1
            tick_lo = first[0] if tick_lo is None else min(tick_lo, first[0])
            tick_hi = first[0] if tick_hi is None else max(tick_hi, first[0])
            if first_fail is None:
                first_fail = (offsets, record)
            last_fail = (offsets, record)
    if not violating:
        verdict = "signable"
    elif not passing:
        verdict = "must-violate"
    else:
        verdict = "pending"
    coverage = {
        "complete": True, "combinations": 3 ** lanes, "order": ORDER, "canonical": CANONICAL,
        "counts": {"passing": passing, "violating": violating},
        "rules": dict(rules), "digest": digest.hexdigest(),
        "first_violation_ticks": [tick_lo, tick_hi] if tick_lo is not None else None,
        "verification_beats": {"first": -1, "last": context.ticks, "count": context.ticks + 2},
    }
    witnesses = []
    if first_pass is not None:
        witnesses.append(_witness("pass", context, first_pass))
    if verdict == "pending":
        witnesses.append(_witness("violate", context, first_fail[0]))
    elif verdict == "must-violate":
        coverage["examples"] = [
            {"offsets": list(offsets), **record} for offsets, record in (first_fail, last_fail)
        ]
    structural = [item for lane in context.extensions for group in lane for item in group]
    return {"verdict": verdict, "label": LABELS[verdict], "passed": verdict == "signable",
            "reference": deterministic(program, policy),
            "allowed_offsets": list(VALUES), "combinations": 3 ** lanes,
            "order": ORDER, "counts": {"passing": passing, "violating": violating},
            "verification_beats": coverage["verification_beats"],
            "witnesses": witnesses, "coverage": coverage,
            "extensions": structural}


def replay(program: Program, policy: Policy, offsets):
    """Recompute one explicit offset combination, for reviewing a witness."""
    context = Context(program, policy)
    picked = validate_offsets(offsets, context.lanes)
    return context.detail(picked)


def deterministic(program: Program, policy: Policy):
    """The zero-offset decision, unchanged from the deterministic-clock receipt."""
    policy.validate(program.clock)
    peaks = 0
    concurrency_failure = None
    for tick, mask in enumerate(program.wave):
        opened = mask.bit_count()
        peaks = max(peaks, opened)
        if opened > policy.parallel and concurrency_failure is None:
            concurrency_failure = {"rule": "parallel", "tick": tick, "observed": opened}
    shortest = None
    dark_failures = []
    for lane in range(program.clock.lanes):
        last_close = None
        lane_failure = None
        for start, end in open_spans(program, lane, 0, program.clock.ticks):
            if last_close is not None:
                gap = start - last_close
                shortest = gap if shortest is None else min(shortest, gap)
                if gap < policy.dark and lane_failure is None:
                    lane_failure = {"rule": "dark", "tick": start, "lane": lane,
                                    "previous_close": last_close, "observed": gap}
            last_close = end
        if lane_failure:
            dark_failures.append(lane_failure)
    candidates = ([concurrency_failure] if concurrency_failure else []) + dark_failures
    first = min(candidates, key=lambda item: (item["tick"], item.get("lane", -1)), default=None)
    return {"passed": first is None, "peak_parallel": peaks, "minimum_dark": shortest, "first": first}

