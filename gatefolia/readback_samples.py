"""Deterministic segmented readback material for the rehearsal and the desk."""
from base64 import b64decode, b64encode

from .geometry import Clock
from .program import Program

LANES = 8
TICKS = 65_536


def wide_plan() -> Program:
    """Eight lanes with staggered two-thousand-tick openings across the full span."""
    wave = bytearray(TICKS)
    for lane in range(LANES):
        bit = 1 << lane
        for start in range(lane * 97, TICKS, 4096):
            for tick in range(start, min(start + 2048, TICKS)):
                wave[tick] |= bit
    return Program(Clock(LANES, 50, TICKS), bytes(wave))


def _planes(wave, start, ticks, blank=None):
    width = (ticks + 7) // 8
    state = bytearray(width * LANES)
    valid = bytearray(width * LANES)
    for offset in range(ticks):
        mask = wave[start + offset]
        byte, bit = offset >> 3, 1 << (offset & 7)
        while mask:
            low = mask & -mask
            state[(low.bit_length() - 1) * width + byte] |= bit
            mask ^= low
    for lane in range(LANES):
        for offset in range(ticks):
            valid[lane * width + (offset >> 3)] |= 1 << (offset & 7)
    for lane, low, high in blank or ():
        for offset in range(low, high):
            valid[lane * width + (offset >> 3)] &= ~(1 << (offset & 7))
            state[lane * width + (offset >> 3)] &= ~(1 << (offset & 7))
    return state, valid


def fragment(program, start, ticks, reading, source="采集机甲", polarity="normal",
             blank=None, segment=None, replaces=None):
    state, valid = _planes(bytearray(program.wave), start, ticks, blank)
    if polarity == "inverted":
        for index in range(len(state)):
            state[index] ^= valid[index]
    document = {"reading": reading, "source": source, "polarity": polarity, "start": start,
                "ticks": ticks, "state": b64encode(bytes(state)).decode("ascii"),
                "valid": b64encode(bytes(valid)).decode("ascii")}
    if segment is not None:
        document["segment"] = segment
    if replaces is not None:
        document["replaces"] = replaces
    return document


def flip(document, lane, tick):
    width = (document["ticks"] + 7) // 8
    offset = tick - document["start"]
    state = bytearray(b64decode(document["state"]))
    state[lane * width + (offset >> 3)] ^= 1 << (offset & 7)
    document["state"] = b64encode(bytes(state)).decode("ascii")
    return document


CONFLICT_AT = (5, 5000)
GAP_AT = (5, 100, 103)


def campaign(program, pieces=16):
    """Two machines over interleaved windows of the same plan.

    The normal-polarity machine reads the whole span in 16 contiguous pieces;
    the inverted machine reads the same plan from tick 4096 onward in 16
    slightly shorter pieces.  Submissions alternate between the two readings.
    """
    span = program.clock.ticks
    long_span = -(-span // pieces)
    short_start = 4096
    short_span = short_start + -(-(span - short_start) // pieces) * pieces
    documents = []
    for index in range(pieces):
        start = index * long_span
        documents.append(fragment(program, start, min(long_span, span - start), "r0",
                                  source="采集机甲", polarity="normal", segment=f"r0-{index:02d}"))
        start = short_start + index * (short_span - short_start) // pieces
        end = short_start + (index + 1) * (short_span - short_start) // pieces
        documents.append(fragment(program, start, end - start, "r1", source="采集机乙",
                                  polarity="inverted", segment=f"r1-{index:02d}"))
    return documents


def _owner(documents, tick, reading):
    for document in documents:
        if document["reading"] == reading and document["start"] <= tick < document["start"] + document["ticks"]:
            return document
    return None


def disputed(program):
    """Campaign with one lane/tick observed differently by the two machines."""
    documents = campaign(program)
    lane, tick = CONFLICT_AT
    flip(_owner(documents, tick, "r0"), lane, tick)
    return documents


def late_fragment(program):
    """An unrelated fragment that arrives late and claims nothing else."""
    return [fragment(program, 0, 512, "r9", source="备用机", segment="late")]


def replacement(program):
    """Retire the normal-polarity reading, but leave one cell genuinely unread."""
    lane, low, high = GAP_AT
    document = fragment(program, 0, program.clock.ticks, "r0b", source="采集机甲",
                        segment="r0-full", replaces="r0")
    blanked(document, lane, low, high)
    return [document]


def blanked(document, lane, low, high):
    """Clear the validity bits of a tick range so it stays pending after replacement."""
    width = (document["ticks"] + 7) // 8
    state = bytearray(b64decode(document["state"]))
    valid = bytearray(b64decode(document["valid"]))
    for offset in range(low, high):
        valid[lane * width + (offset >> 3)] &= ~(1 << (offset & 7))
        state[lane * width + (offset >> 3)] &= ~(1 << (offset & 7))
    document["state"] = b64encode(bytes(state)).decode("ascii")
    document["valid"] = b64encode(bytes(valid)).decode("ascii")
    return document
