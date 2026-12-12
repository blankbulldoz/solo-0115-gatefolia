from . import archive, codec, comparison, contracts, readbacks, recode, receipts, window
from .faults import Rejected
from .qualification import qualify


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


def readback(vault, data):
    plan = codec.decode(contracts.packet(data.get("packet")))
    return readbacks.record(vault, plan, contracts.readback_name(data),
                            contracts.segments(data), contracts.revision(data))


def readback_signoff(vault, data):
    return readbacks.signoff(vault, contracts.packet(data.get("packet")), contracts.policy(data),
                             contracts.readback_name(data), contracts.revision(data))


def readback_replay(vault, data):
    plan = codec.decode(contracts.packet(data.get("packet")))
    return readbacks.replay(vault, plan, contracts.readback_name(data), contracts.revision(data))


ACTIONS = {"intake": intake, "scope": scope, "compare": compare, "convert": convert,
           "qualification": qualification, "publish": publish, "verify": verify,
           "readback": readback, "readback-signoff": readback_signoff,
           "readback-replay": readback_replay}
