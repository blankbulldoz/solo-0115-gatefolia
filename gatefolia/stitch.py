"""Stitch segmented readbacks into a per-lane three-state map.

A segment carries one plane per lane for the observed gate state and one for
the validity mask.  Bit ``j`` of byte ``k`` of a lane plane is tick
``start + 8*k + j`` (low bit first, matching the V2 wire format).  Only ticks
whose validity bit is set count as observations; a zero state bit with a clear
validity bit is a missed read, not a confirmed closed gate.

Polarity belongs to the acquisition machine: ``inverted`` means a raw one bit
means a closed gate, so the normalised value is ``raw ^ valid``.
"""
from base64 import b64encode
from dataclasses import dataclass
from hashlib import sha256
import json

NORMAL = "normal"
INVERTED = "inverted"
POLARITIES = (NORMAL, INVERTED)
GAP_SAMPLE = 32


@dataclass(frozen=True, slots=True)
class Segment:
    reading_id: str
    source: str
    polarity: str
    segment_id: str
    start: int
    ticks: int
    state: bytes
    valid: bytes
    reading_ordinal: int
    segment_ordinal: int

    @property
    def width(self):
        return (self.ticks + 7) // 8

    def lane_int(self, blob, lane):
        return int.from_bytes(blob[lane * self.width:(lane + 1) * self.width], "little")

    def raw_bit(self, lane, tick):
        offset = tick - self.start
        return (self.state[lane * self.width + (offset >> 3)] >> (offset & 7)) & 1

    def valid_bit(self, lane, tick):
        offset = tick - self.start
        return (self.valid[lane * self.width + (offset >> 3)] >> (offset & 7)) & 1

    def covers(self, lane, tick):
        return self.start <= tick < self.start + self.ticks and bool(self.valid_bit(lane, tick))

    def observation(self, lane, tick, plan_bit):
        raw = self.raw_bit(lane, tick)
        value = raw ^ 1 if self.polarity == INVERTED else raw
        return {"reading": self.reading_id, "source": self.source, "segment": self.segment_id,
                "offset": tick - self.start, "polarity": self.polarity, "raw": raw,
                "value": value, "matches_plan": value == plan_bit}


def lane_planes(wave: bytes, lanes: int, ticks: int) -> bytes:
    """Pack the plan wave into lane-major planes (width bytes per lane)."""
    width = (ticks + 7) // 8
    out = bytearray(width * lanes)
    for tick, mask in enumerate(wave):
        byte, bit = tick >> 3, 1 << (tick & 7)
        while mask:
            low = mask & -mask
            out[(low.bit_length() - 1) * width + byte] |= bit
            mask ^= low
    return bytes(out)


def _lowest(mask):
    return (mask & -mask).bit_length() - 1


def _sparse(mask):
    """Ticks of the set bits, ascending."""
    out = []
    while mask:
        low = mask & -mask
        out.append(low.bit_length() - 1)
        mask ^= low
    return out


def _owner(segments, lane, tick, ticks):
    if tick < 0 or tick >= ticks:
        return None
    for segment in sorted(segments, key=lambda s: (s.reading_ordinal, s.segment_ordinal)):
        if segment.covers(lane, tick):
            return {"reading": segment.reading_id, "source": segment.source,
                    "segment": segment.segment_id, "tick": tick, "offset": tick - segment.start}
    return None


def _run(mask, start, ticks):
    """Length of the contiguous set-bit run beginning at ``start``."""
    following = (~mask) >> start
    return _lowest(following) if following else ticks - start


def _pending_cells(mask, plan_int, limit=GAP_SAMPLE):
    cells = []
    while mask and len(cells) < limit:
        tick = _lowest(mask)
        cells.append({"tick": tick, "plan": (plan_int >> tick) & 1})
        mask &= mask - 1
    return cells


def _observations(segments, lane, tick, plan_bit):
    return [segment.observation(lane, tick, plan_bit) for segment in
            sorted(segments, key=lambda s: (s.reading_ordinal, s.segment_ordinal))
            if segment.covers(lane, tick)]


def _evidence(segments, lane, tick, plan_int):
    return {"tick": tick, "plan": (plan_int >> tick) & 1,
            "observations": _observations(segments, lane, tick, (plan_int >> tick) & 1)}


def evaluate(*, readback_id, revision, lanes, tick_us, ticks, plan, segments, readings,
             plan_packet_id, plan_wave_id):
    width = (ticks + 7) // 8
    full = (1 << ticks) - 1
    totals = {"agreed": 0, "deviation": 0, "conflict": 0, "pending": 0}
    agree, deviate, contested = [], [], []
    details = []
    for lane in range(lanes):
        plan_int = int.from_bytes(plan[lane * width:(lane + 1) * width], "little")
        yes = no = 0
        for segment in segments:
            raw = segment.lane_int(segment.state, lane)
            valid = segment.lane_int(segment.valid, lane)
            value = ((raw ^ valid) & valid) if segment.polarity == INVERTED else (raw & valid)
            yes |= value << segment.start
            no |= (valid ^ value) << segment.start
        conflict = yes & no
        observed = yes | no
        pending = full & ~observed
        agreed = ((yes & plan_int) | (no & ~plan_int & full)) & ~conflict
        deviation = ((yes & ~plan_int) | (no & plan_int)) & ~conflict & full
        counts = {"agreed": agreed.bit_count(), "deviation": deviation.bit_count(),
                  "conflict": conflict.bit_count(), "pending": pending.bit_count()}
        for key, value in counts.items():
            totals[key] += value
        row = {"lane": lane, **counts, "first_difference": None, "first_pending": None,
               "first_conflict": None, "pending_ranges": [], "differences": [], "conflicts": []}
        agree.append(agreed.to_bytes(width, "little"))
        deviate.append(deviation.to_bytes(width, "little"))
        contested.append(conflict.to_bytes(width, "little"))
        if deviation:
            spots = _sparse(deviation)
            row["first_difference"] = _evidence(segments, lane, spots[0], plan_int)
            row["first_difference"]["observed"] = (yes >> spots[0]) & 1
            row["differences"] = [_evidence(segments, lane, tick, plan_int)
                                  for tick in spots[:GAP_SAMPLE]]
        if conflict:
            spots = _sparse(conflict)
            row["first_conflict"] = _evidence(segments, lane, spots[0], plan_int)
            row["conflicts"] = [_evidence(segments, lane, tick, plan_int)
                                for tick in spots[:GAP_SAMPLE]]
        if pending:
            start = _lowest(pending)
            end = start + _run(pending, start, ticks)
            row["first_pending"] = {
                "tick": start, "range": [start, end],
                "before": _owner(segments, lane, start - 1, ticks),
                "after": _owner(segments, lane, end, ticks),
                "cells": _pending_cells(pending, plan_int)}
            unscanned = pending
            while unscanned and len(row["pending_ranges"]) < GAP_SAMPLE:
                start = _lowest(unscanned)
                length = _run(unscanned, start, ticks)
                row["pending_ranges"].append([start, start + length])
                unscanned &= ~(((1 << length) - 1) << start)
        details.append(row)
    reasons = []
    for key, reason in (("pending", "coverage_incomplete"), ("conflict", "conflict"),
                        ("deviation", "deviation")):
        if totals[key]:
            reasons.append(reason)
    signoff = {
        "eligible": not reasons,
        "reasons": reasons,
        "totals": {**totals, "cells": lanes * ticks},
        "observed": totals["agreed"] + totals["deviation"] + totals["conflict"],
        "contested": totals["conflict"] == 0,
    }
    return {
        "readback_id": readback_id, "revision": revision, "lanes": lanes, "tick_us": tick_us,
        "ticks": ticks, "plan": {"packet_id": plan_packet_id, "wave_id": plan_wave_id},
        "readings": readings, "signoff": signoff, "lanes_detail": details,
        "planes": {"width": width, "agree": [_s(b) for b in agree], "deviation": [_s(b) for b in deviate],
                   "conflict": [_s(b) for b in contested]},
    }


def _s(blob):
    return b64encode(blob).decode("ascii")


def canonical(verdict) -> bytes:
    return json.dumps(verdict, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("ascii")


def evidence(verdict) -> str:
    return sha256(canonical(verdict)).hexdigest()
