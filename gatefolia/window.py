from .faults import Rejected
from .program import Program
from .runs import open_spans


def observe(program: Program, start: int, end: int):
    if not 0 <= start < end <= program.clock.ticks:
        raise Rejected("window_bounds", "窗口须在谱内且至少包含一拍")
    rows = []
    for lane in range(program.clock.lanes):
        spans = list(open_spans(program, lane, start, end))
        rows.append({"lane": lane, "spans": spans, "open_ticks": sum(hi - lo for lo, hi in spans)})
    return {"start": start, "end": end, "tick_us": program.clock.tick_us, "rows": rows}
