from . import archive, codec, comparison, contracts, receipts, recode, window
from .faults import Rejected
from .identity import packet_identity, wave_identity
from .qualification import qualify
from .receipts import canonical
from .splice import splice as build_splice


def intake(vault, data):
    return codec.decode(contracts.packet(data.get("packet"))).view()


def scope(vault, data):
    accepted = codec.decode(contracts.packet(data.get("packet")))
    start = contracts.integer(data, "start", "起拍")
    end = contracts.integer(data, "end", "止拍")
    return {"packet_id": accepted.packet_id, **window.observe(accepted.program, start, end)}


def compare(vault, data):
    left = codec.decode(contracts.packet(data.get("packet")))
    right = codec.decode(contracts.packet(data.get("reference")))
    return {"packet_id": left.packet_id, "reference_id": right.packet_id,
            **comparison.compare(left.program, right.program)}


def convert(vault, data):
    goal = contracts.integer(data, "version", "目标格式")
    check, artifact = recode.transcode(contracts.packet(data.get("packet")), goal)
    return {"packet": contracts.binary(artifact), **check.view()}


def qualification(vault, data):
    accepted = codec.decode(contracts.packet(data.get("packet")))
    rules = contracts.policy(data)
    return {"packet_id": accepted.packet_id, "policy": rules.view(), **qualify(accepted.program, rules)}


def publish(vault, data):
    return archive.publish(vault, contracts.packet(data.get("packet")), contracts.policy(data))


def verify(vault, data):
    accepted = codec.decode(contracts.packet(data.get("packet")))
    record = data.get("receipt")
    if not isinstance(record, dict):
        raise Rejected("receipt_required", "请提交收条对象")
    return receipts.validate(accepted, record)


def splice(vault, data):
    left_raw = contracts.packet(data.get("packet"))
    right_raw = contracts.packet(data.get("reference"))
    start = contracts.integer(data, "start", "候选起点")
    end = contracts.integer(data, "end", "候选止点")
    goal = contracts.integer(data, "version", "目标格式")
    if goal not in (1, 2):
        raise Rejected("version", "目标格式只支持第一代或第二代")
    rules = contracts.policy(data)
    left = codec.decode(left_raw)
    right = codec.decode(right_raw)
    made = build_splice(left.program, right.program, start, end, rules)
    artifact = codec.encode(made.program, goal)
    reread = codec.decode(artifact)
    if (reread.wave_id != wave_identity(made.program)
            or not comparison.compare(made.program, reread.program)["equal"]):
        raise Rejected("round_trip", "复读与接好的整段不一致，未发制件", status=500)
    ticks = made.program.clock.ticks
    # The seam sits between two ticks: the left original accounts for the
    # half-open interval [0, tick) and the right for [tick, ticks).
    record = {
        "schema": 1,
        "tick": made.tick,
        "candidates": made.seam["candidates"],
        "segments": [
            {"side": "left", "packet_id": left.packet_id, "wave_id": left.wave_id,
             "version": left.version, "start": 0, "end": made.tick},
            {"side": "right", "packet_id": right.packet_id, "wave_id": right.wave_id,
             "version": right.version, "start": made.tick, "end": ticks},
        ],
        "closed_ticks": made.seam["closed_ticks"],
        "dark": made.seam["dark"],
        "policy": rules.view(),
        "qualification": made.qualification,
    }
    seam_id = packet_identity(canonical(record))
    return {"packet": contracts.binary(artifact), **reread.view(),
            "splice": {"seam_id": seam_id, **record}}


ACTIONS = {"intake": intake, "scope": scope, "compare": compare, "convert": convert,
           "qualification": qualification, "publish": publish, "verify": verify,
           "splice": splice}
