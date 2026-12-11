from .faults import Rejected
from .program import Program


def compare(reference: Program, received: Program):
    if reference.clock != received.clock:
        raise Rejected("incomparable", "对读的拍数、单拍时长与闸位数须一致")
    disagreements = [0] * reference.clock.lanes
    first = None
    changed_ticks = 0
    for tick, (expected, actual) in enumerate(zip(reference.wave, received.wave)):
        delta = expected ^ actual
        if not delta:
            continue
        changed_ticks += 1
        if first is None:
            first = {"tick": tick, "reference": expected, "received": actual}
        while delta:
            low = delta & -delta
            disagreements[low.bit_length() - 1] += 1
            delta ^= low
    return {"equal": first is None, "first": first, "changed_ticks": changed_ticks, "by_lane": disagreements}
