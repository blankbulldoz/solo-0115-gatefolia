"""Segmented readback fragments: parse, validate, and merge into a kept set.

A fragment is one acquisition pass over ``[start, start+ticks)`` with, per
lane, a state plane and a validity plane.  ``valid = 0`` is an unread cell and
must stay pending; ``valid = 1`` is a real observation whose value is the raw
state bit, flipped when the acquisition machine's gate polarity is inverted.

A supplement either adds new fragments or explicitly retires a whole reading
with ``replaces``.  Without that field nothing can erase an earlier
observation, so a conflicting pair is only cleared by replacement, and cells
the replacement does not cover fall back to pending rather than closed.
"""
from base64 import b64decode, b64encode
from binascii import Error as Base64Error
import re

from . import stitch
from .faults import Rejected
from .limits import MAX_SEGMENT_PLANE, MAX_TICKS

NAME = re.compile(r"[A-Za-z0-9_.:-]{1,64}\Z")


def _name(value, label):
    if not isinstance(value, str) or NAME.fullmatch(value) is None:
        raise Rejected("segment_field", f"{label}格式无效")
    return value


def _count(raw, key, label):
    value = raw.get(key)
    if type(value) is not int or value < 0:
        raise Rejected("segment_field", f"{label}须为非负整数")
    return value


def _plane(raw, key, length, label):
    value = raw.get(key)
    if not isinstance(value, str):
        raise Rejected("segment_field", f"{label}须为 Base64 字符串")
    if len(value) > 4 * ((length + 2) // 3):
        raise Rejected("segment_plane", f"{label}超过声明的平面长度")
    try:
        blob = b64decode(value, validate=True)
    except (Base64Error, ValueError) as exc:
        raise Rejected("segment_plane", f"{label}不是有效的 Base64") from exc
    if len(blob) != length:
        raise Rejected("segment_plane", f"{label}长度与分段不符")
    return blob


def parse(raw, clock, ordinal):
    if not isinstance(raw, dict):
        raise Rejected("segment_field", "分段须为 JSON 对象")
    start = _count(raw, "start", "起始拍")
    ticks = _count(raw, "ticks", "分段拍数")
    if ticks < 1 or start + ticks > clock.ticks:
        raise Rejected("segment_range", "分段时轴须落在计划谱内")
    width = (ticks + 7) // 8
    if width > MAX_SEGMENT_PLANE or width > clock.plane_bytes:
        raise Rejected("segment_range", "每路平面超过 8,192 字节")
    state = _plane(raw, "state", width * clock.lanes, "状态平面")
    valid = _plane(raw, "valid", width * clock.lanes, "有效平面")
    used = ticks % 8
    if used:
        for lane in range(clock.lanes):
            tail = (lane + 1) * width - 1
            if (state[tail] | valid[tail]) >> used:
                raise Rejected("segment_pad", "分段平面末字节的未用位应为零")
    reading = _name(raw.get("reading"), "来源读数编号")
    source = raw.get("source")
    if not isinstance(source, str) or not 1 <= len(source) <= 64:
        raise Rejected("segment_field", "来源须为 1–64 字符的字符串")
    polarity = raw.get("polarity", stitch.NORMAL)
    if polarity not in stitch.POLARITIES:
        raise Rejected("segment_polarity", "开闸极性只支持 normal 或 inverted")
    segment = raw.get("segment")
    segment = f"#{ordinal}" if segment is None else _name(segment, "分段编号")
    replaces = raw.get("replaces")
    if replaces is not None:
        replaces = _name(replaces, "替换目标")
    return {"reading": reading, "source": source, "polarity": polarity, "segment": segment,
            "start": start, "ticks": ticks, "state": state, "valid": valid, "replaces": replaces}


def document(items):
    return [{"reading": item["reading"], "source": item["source"], "polarity": item["polarity"],
             "segment": item["segment"], "start": item["start"], "ticks": item["ticks"],
             "state": b64encode(item["state"]).decode("ascii"),
             "valid": b64encode(item["valid"]).decode("ascii"), "replaces": item["replaces"]}
            for item in items]


def assemble(base, raw_segments, clock):
    """Validate a supplement against base items; a bad fragment never poisons base."""
    rejected = []
    valid = []
    for ordinal, raw in enumerate(raw_segments):
        try:
            valid.append(parse(raw, clock, ordinal))
        except Rejected as exc:
            rejected.append({"index": ordinal, "code": exc.code, "message": str(exc)})
    known = {item["reading"] for item in base}
    sources = {item["reading"]: (item["source"], item["polarity"]) for item in base}
    usable = []
    for ordinal, item in enumerate(valid):
        if item["replaces"] is not None and item["replaces"] not in known:
            rejected.append({"index": ordinal, "code": "segment_reference",
                             "message": "替换目标不在已收读数内"})
            continue
        identity = sources.setdefault(item["reading"], (item["source"], item["polarity"]))
        if identity != (item["source"], item["polarity"]):
            rejected.append({"index": ordinal, "code": "segment_identity",
                             "message": "同一读数编号不能混用来源或极性"})
            continue
        usable.append(item)
    retired = {item["replaces"] for item in usable if item["replaces"] is not None}
    kept = [item for item in base if item["reading"] not in retired]
    by_key = {(item["reading"], item["segment"]): item for item in kept}
    duplicates = []
    for item in usable:
        key = (item["reading"], item["segment"])
        if key in by_key:
            previous = by_key[key]
            if (previous["start"], previous["ticks"], previous["state"], previous["valid"],
                    previous["polarity"]) == (item["start"], item["ticks"], item["state"],
                                              item["valid"], item["polarity"]):
                duplicates.append({"reading": key[0], "segment": key[1]})
            else:
                rejected.append({"index": None, "code": "segment_duplicate",
                                 "message": "同一分段编号内容不同，请用 replaces 明确替换"})
            continue
        by_key[key] = item
        kept.append(item)
    return kept, rejected, duplicates, sorted(retired)


def segments(items):
    """Turn kept items into stitch segments with stable reading order."""
    order = {}
    output = []
    for index, item in enumerate(items):
        order.setdefault(item["reading"], len(order))
        output.append(stitch.Segment(
            reading_id=item["reading"], source=item["source"], polarity=item["polarity"],
            segment_id=item["segment"], start=item["start"], ticks=item["ticks"],
            state=item["state"], valid=item["valid"],
            reading_ordinal=order[item["reading"]], segment_ordinal=index))
    return output


def summary(items):
    return [{"reading": item["reading"], "source": item["source"], "polarity": item["polarity"],
             "segment": item["segment"], "start": item["start"], "ticks": item["ticks"],
             "replaces": item["replaces"]} for item in items]
