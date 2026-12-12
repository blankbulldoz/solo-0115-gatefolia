from . import archive, codec, comparison, contracts, pageinbox, paging, recode, receipts, window
from .faults import Rejected
from .identity import wave_identity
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


def page_export(vault, data):
    """把一份已查验谱导出为 1024 字节定长页组。"""
    accepted = codec.decode(contracts.packet(data.get("packet")))
    frames = paging.paginate(accepted.program)
    return {
        "group_id": paging.group_identity(accepted.program).hex(),
        "page_count": len(frames),
        "page_bytes": paging.PAGE_BYTES,
        "wave_id": accepted.wave_id,
        "pages": [contracts.binary(frame) for frame in frames],
    }


def page_check(vault, data):
    """交回任意顺序的页组，逐页核对并在完整时复原出原谱。"""
    values = data.get("pages")
    if not isinstance(values, list) or not values or not all(isinstance(item, str) for item in values):
        raise Rejected("pages_required", "请提交至少一个 Base64 编码页")
    if len(values) > paging.MAX_PAGES * 2:
        raise Rejected("pages_limit", "单次交回页数超限")
    inbox = pageinbox.Inbox()
    for item in values:
        try:
            raw = contracts.packet(item)
        except Rejected as exc:
            inbox.faults.append({"code": exc.code, "message": str(exc), "offset": exc.offset})
            continue
        inbox.feed(raw)
    state = inbox.status()
    if not state["assembled"]:
        detail = {key: state[key] for key in
                  ("missing", "gaps", "overlaps", "span_faults", "faults", "foreign")
                  if state.get(key)}
        raise Rejected(state["reason"], "页组未通过完整核对，不能复原签收", status=422, detail=detail)
    program = inbox.assemble()
    state["wave_id"] = wave_identity(program)
    state["restored_ticks"] = program.clock.ticks
    return state


ACTIONS = {"intake": intake, "scope": scope, "compare": compare, "convert": convert,
           "qualification": qualification, "publish": publish, "verify": verify,
           "page-export": page_export, "page-check": page_check}
