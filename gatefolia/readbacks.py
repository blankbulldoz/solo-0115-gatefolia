"""Persist segmented readback revisions and issue plan-bound signoffs."""
import json
import time

from . import readback, stitch
from .archive import publish
from .codec import decode
from .faults import Rejected
from .receipts import canonical

MAX_SEGMENTS = 64


def _row(connection, readback_id, revision):
    row = connection.execute(
        "SELECT revision, parent, plan_packet_id, document, verdict, evidence FROM gatefolio_readbacks "
        "WHERE readback_id = ? AND revision = ?", (readback_id, revision)).fetchone()
    if not row:
        raise Rejected("readback_missing", "找不到这次回读的结论", status=404)
    return row


def _latest(connection, readback_id):
    value = connection.execute(
        "SELECT MAX(revision) FROM gatefolio_readbacks WHERE readback_id = ?", (readback_id,)).fetchone()[0]
    if value is None:
        raise Rejected("readback_missing", "找不到这次回读的结论", status=404)
    return value


def _items(row, plan):
    return [readback.parse(raw, plan.program.clock, index)
            for index, raw in enumerate(json.loads(row[3]))]


def _document(items):
    return json.dumps(readback.document(items), ensure_ascii=True, sort_keys=True,
                      separators=(",", ":")).encode("ascii")


def _evaluate(plan, readback_id, revision, parent, items, extra):
    clock = plan.program.clock
    output = stitch.evaluate(
        readback_id=readback_id, revision=revision, lanes=clock.lanes, tick_us=clock.tick_us,
        ticks=clock.ticks, plan=stitch.lane_planes(plan.program.wave, clock.lanes, clock.ticks),
        segments=readback.segments(items), readings=_readings(items),
        plan_packet_id=plan.packet_id, plan_wave_id=plan.wave_id)
    output.update(parent=parent, segments=readback.summary(items), **extra)
    output["evidence"] = stitch.evidence(output)
    return output


def _readings(items):
    output = []
    seen = set()
    for item in items:
        if item["reading"] not in seen:
            seen.add(item["reading"])
            output.append({"reading": item["reading"], "source": item["source"]})
    return output


def record(vault, plan, readback_id, raw_segments, base_revision=None):
    if not 1 <= len(raw_segments) <= MAX_SEGMENTS:
        raise Rejected("segment_count", f"每次最多提交 {MAX_SEGMENTS} 份分段", status=413)
    started = time.perf_counter()
    with vault.exclusive() as connection:
        latest = connection.execute(
            "SELECT MAX(revision) FROM gatefolio_readbacks WHERE readback_id = ?", (readback_id,)).fetchone()[0]
        if latest is None:
            if base_revision not in (None, 0):
                raise Rejected("readback_missing", "首次回读没有可用的基础结论", status=404)
            base_items, parent, revision = [], 0, 1
        else:
            if base_revision is None:
                base_revision = latest
            if type(base_revision) is not int or not 1 <= base_revision <= latest:
                raise Rejected("revision_missing", "补采所依据的结论不存在", status=404)
            row = _row(connection, readback_id, base_revision)
            if row[2] != plan.packet_id:
                raise Rejected("plan_mismatch", "补采所依据的结论属于另一份谱件", status=422)
            base_items = _items(row, plan)
            parent, revision = base_revision, latest + 1
        kept, rejected, duplicates, retired = readback.assemble(base_items, raw_segments, plan.program.clock)
        if not kept:
            detail = "；".join(f"第 {item['index']} 份：{item['message']}"
                              for item in rejected if item["index"] is not None)
            raise Rejected("segment_required",
                           f"没有可用的分段回读{f'（{detail}）' if detail else ''}", status=422)
        output = _evaluate(plan, readback_id, revision, parent, kept,
                           {"rejected": rejected, "deduplicated": duplicates, "replaced": retired})
        connection.execute(
            "INSERT INTO gatefolio_readbacks(readback_id, revision, parent, plan_packet_id, plan_wave_id,"
            " document, verdict, evidence, eligible) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (readback_id, revision, parent, plan.packet_id, plan.wave_id, _document(kept),
             canonical(output), output["evidence"], 1 if output["signoff"]["eligible"] else 0))
    output["elapsed_ms"] = round((time.perf_counter() - started) * 1000, 1)
    return output


def load(vault, readback_id, revision=None):
    with vault.transaction() as connection:
        wanted = _latest(connection, readback_id) if revision is None else revision
        row = _row(connection, readback_id, wanted)
    result = json.loads(row[4])
    stamped = result.pop("evidence", None)
    if stamped != row[5] or stitch.evidence(result) != row[5]:
        raise Rejected("readback_integrity", "存档结论未通过证据核验", status=500)
    result["evidence"] = stamped
    return result


def replay(vault, plan, readback_id, revision=None):
    with vault.transaction() as connection:
        wanted = _latest(connection, readback_id) if revision is None else revision
        row = _row(connection, readback_id, wanted)
    items = _items(row, plan)
    stored = json.loads(row[4])
    output = _evaluate(plan, readback_id, row[0], row[1], items,
                       {key: stored[key] for key in ("rejected", "deduplicated", "replaced")})
    return {"matched": output["evidence"] == row[5], "stored_evidence": row[5],
            "revision": row[0], "parent": row[1],
            "stored_signoff": stored.get("signoff"), "replayed_signoff": output["signoff"],
            "stored_totals": stored.get("signoff", {}).get("totals"), "evidence": output["evidence"]}


def signoff(vault, plan_raw, policy, readback_id, revision=None):
    plan = decode(plan_raw)
    result = load(vault, readback_id, revision)
    if result["plan"]["packet_id"] != plan.packet_id:
        raise Rejected("plan_mismatch", "这次回读依据的不是当前谱件", status=422)
    if not result["signoff"]["eligible"]:
        labels = {"coverage_incomplete": "仍有待核格", "conflict": "仍有相反观测",
                  "deviation": "存在确定偏离"}
        reasons = result["signoff"]["reasons"]
        raise Rejected("readback_unresolved",
                       "回读未通过：" + "、".join(labels.get(name, name) for name in reasons), status=422)
    record_out = publish(vault, plan_raw, policy)
    return {"receipt": record_out, "evidence": result["evidence"], "revision": result["revision"],
            "signoff": result["signoff"]}
