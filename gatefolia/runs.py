from .program import Program


def open_spans(program: Program, lane: int, start: int, end: int):
    bit = 1 << lane
    first = None
    for tick in range(start, end):
        if program.wave[tick] & bit:
            if first is None:
                first = tick
        elif first is not None:
            yield first, tick
            first = None
    if first is not None:
        yield first, end
