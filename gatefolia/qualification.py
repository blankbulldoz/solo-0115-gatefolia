from .policy import Policy
from .program import Program
from .runs import open_spans


def qualify(program: Program, policy: Policy):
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
