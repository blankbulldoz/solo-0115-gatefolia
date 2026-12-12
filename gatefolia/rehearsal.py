"""Run a bounded desk handover using the normal HTTP interface and sample artifacts."""
import argparse
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from . import pulse_rehearsal
from .contracts import binary, packet
from .server import Desk
from .vault import Vault
from .visit import Visit

WORKFLOWS = ("issue", "intake", "scope", "compare", "align", "benchmark", "convert",
             "qualify", "publish", "original", "register", "verify", "receipt")


def check(holds, label):
    if not holds:
        raise RuntimeError(label)


def _encoded_pair(visit, reference_program, received_program):
    from .codec import encode
    reference = binary(encode(reference_program, 1))
    received = binary(encode(received_program, 2))
    # 两代原件分别复查拍号：解码视图必须保留同一时钟。
    ref_view = visit.post("intake", {"packet": reference})
    rec_view = visit.post("intake", {"packet": received})
    check(ref_view["ticks"] == reference_program.clock.ticks
          and rec_view["ticks"] == received_program.clock.ticks, "两代原件拍号复查失败")
    return reference, received, ref_view, rec_view


def _align_workflow(visit, name):
    from .codec import encode
    if name == "benchmark":
        program, _ = pulse_rehearsal.benchmark_pair()
        reference = binary(encode(program, 1))
        received = binary(encode(program, 2))
        payload = {"packet": reference, "reference": received,
                   "span": pulse_rehearsal.BENCHMARK_SPAN, "tolerance": 0.0}
        started = time.perf_counter()
        result = visit.post("align", payload)
        elapsed = time.perf_counter() - started
        check(result["candidate_count"] == 2 * pulse_rehearsal.BENCHMARK_SPAN + 1, "满候选场景偏移数不符")
        check(elapsed < 2.0, "整段对读超出两秒预算")
        perfect = [item["shift"] for item in result["candidates"] if item["viable"]]
        check(0 in perfect and result["confirmed_shift"] is None, "标定缺席时不应确认偏移")
        return {"lanes": program.clock.lanes, "ticks": program.clock.ticks,
                "candidates": result["candidate_count"], "viable": result["viable_count"],
                "perfect_offsets": perfect, "elapsed_seconds": round(elapsed, 4),
                "confirmed_shift": result["confirmed_shift"]}

    reference_program, received_program = pulse_rehearsal.rehearsal_pair()
    reference, received, ref_view, rec_view = _encoded_pair(visit, reference_program, received_program)
    span = pulse_rehearsal.REHEARSAL_SPAN
    tolerance = pulse_rehearsal.REHEARSAL_TOLERANCE
    base = {"packet": reference, "reference": received, "span": span, "tolerance": tolerance}

    # 零偏移常规对读对照：同波形两代原件逐拍比较，前一轮读取结果仍可打开。
    twin = binary(encode(reference_program, 2))
    zero = visit.post("compare", {"packet": reference, "reference": twin})
    check(zero["equal"], "零偏移常规对读未判为一致")
    reopened = visit.post("intake", {"packet": reference})
    check(reopened["wave_id"] == ref_view["wave_id"], "前一轮原件读取结果未能重新打开")

    # 无触发的满候选场景：重复脉冲给出多个可成立偏移，全部保留且不确认。
    full = visit.post("align", {**base})
    viable_shifts = [item["shift"] for item in full["candidates"] if item["viable"]]
    check(full["confirmed_shift"] is None and full["ambiguous"], "无触发时不应确认偏移")
    check(pulse_rehearsal.REHEARSAL_SHIFT in viable_shifts, "真实偏移未进入候选")
    for item in full["candidates"]:
        if item["viable"]:
            check(item["overlap_region"]["reference"]["observed"][1]
                  - item["overlap_region"]["reference"]["observed"][0] == item["overlap"],
                  "公共区与重叠拍数不符")

    # 第一轮：触发记录落在两件都有效看过的区间，唯一排除伪并列并确认真实偏移。
    lane_mask = (1 << pulse_rehearsal.REHEARSAL_LANES) - 1
    round_one = visit.post("align", {**base, "triggers": [
        {"tick": 16, "mask": lane_mask}, {"tick": 199, "mask": lane_mask}]})
    check(round_one["confirmed_shift"] == pulse_rehearsal.REHEARSAL_SHIFT, "第一轮未确认真实偏移")
    check(all(note["usable"] and not note["outside"] for note in round_one["triggers"]),
          "第一轮触发应全部落在公共区")
    used_evidence = [{"tick": note["tick"], "matched": note["matched"],
                      "conflicted": note["conflicted"]} for note in round_one["triggers"]]

    # 第二轮：同一对谱，只把记录移到接收件的空尾，触发无法排除伪并列。
    round_two = visit.post("align", {**base, "triggers": [
        {"tick": 248, "mask": 0}, {"tick": 249, "mask": 0}, {"tick": 250, "mask": 0}]})
    check(round_two["confirmed_shift"] is None and round_two["ambiguous"], "空尾触发不应确认偏移")
    check(round_two["viable_count"] == full["viable_count"], "空尾触发不应删减候选")
    retained = [{"shift": item["shift"], "overlap": item["overlap"], "first": item["first"]}
                for item in round_two["candidates"] if item["viable"]]
    # 真实偏移仍保留各自公共区与首差（真实偏移首差为空，伪并列带首差）。
    true_candidate = next(item for item in round_two["candidates"]
                          if item["shift"] == pulse_rehearsal.REHEARSAL_SHIFT)
    check(true_candidate["first"] is None and true_candidate["changed_ticks"] == 0,
          "真实偏移的公共区应逐拍一致")
    return {"clock": {"reference": {k: ref_view[k] for k in ("lanes", "tick_us", "ticks")},
                      "received": {k: rec_view[k] for k in ("lanes", "tick_us", "ticks")}},
            "zero_offset_compare": {"equal": zero["equal"], "wave_id": reopened["wave_id"]},
            "full_candidates": viable_shifts,
            "round_one": {"confirmed_shift": round_one["confirmed_shift"],
                          "triggers": used_evidence},
            "round_two": {"confirmed_shift": round_two["confirmed_shift"],
                          "ambiguous": round_two["ambiguous"], "retained": retained,
                          "triggers": round_two["triggers"]}}


def run(visit, name):
    first = visit.get("sample/ladder?version=1")
    second = visit.get("sample/ladder?version=2")
    a = {"packet": binary(first)}
    b = {"packet": binary(second)}
    if name == "issue":
        check(first != second and first[:4] == second[:4] == b"GFOL", "样件表示不符")
        return {"wire_bytes": [len(first), len(second)]}
    if name == "intake":
        visits = []
        for version, fault in ((1, "short"), (1, "bad-crc"), (1, "inner"), (2, "inner")):
            bad = visit.get(f"sample/ladder?version={version}&fault={fault}")
            status, result = visit.request("intake", {"packet": binary(bad)})
            check(status == 400, "坏谱件没有拒收")
            visits.append([status, result["error"]["code"], result["error"]["offset"]])
        good = visit.post("intake", b)
        check(good["ticks"] == 29, "拒收后读不到正常谱件")
        return {"bad_packets": visits, "good_after": good["ticks"]}
    if name == "scope":
        view = visit.post("scope", {**a, "start": 4, "end": 11})
        check(view["rows"][0]["spans"] == [[4, 7]] and view["rows"][1]["spans"] == [[7, 11]], "窗口剪裁有误")
        status, _ = visit.request("scope", {**a, "start": 4, "end": 30})
        check(status == 400, "越界窗口未拒收")
        return {"spans": [row["spans"] for row in view["rows"]], "outside": status}
    if name == "compare":
        equal = visit.post("compare", {**a, "reference": b["packet"]})
        other = binary(visit.get("sample/together?version=2"))
        different = visit.post("compare", {**a, "reference": other})
        check(equal["equal"] and different["first"]["tick"] == 2, "同谱或首差值有误")
        return {"equal": equal["equal"], "first": different["first"], "by_lane": different["by_lane"]}
    if name in ("align", "benchmark"):
        return _align_workflow(visit, name)
    if name == "convert":
        made = visit.post("convert", {**a, "version": 2})
        reverse = visit.post("convert", {**b, "version": 1})
        check(packet(made["packet"]) == second and packet(reverse["packet"]) == first, "两代成品复读不符")
        return {"wire_bytes": [len(first), len(second)], "round_trip_equal": True}
    if name == "qualify":
        results = []
        for sample in ("ladder", "together", "close-return"):
            entry = {"packet": binary(visit.get(f"sample/{sample}?version=2")), "parallel": 1, "dark": 2}
            result = visit.post("qualification", entry)
            results.append((result["passed"], result["first"]))
        check([x[0] for x in results] == [True, False, False], "资格判定有误")
        return {"outcomes": results}
    condition = {"parallel": 1, "dark": 2}
    record = visit.post("publish", {**a, **condition})
    if name == "publish":
        again = visit.post("publish", {**a, **condition})
        bad = binary(visit.get("sample/ladder?version=2&fault=inner"))
        refused, _ = visit.request("publish", {"packet": bad, **condition})
        incompatible = binary(visit.get("sample/together?version=2"))
        rejected, _ = visit.request("publish", {"packet": incompatible, **condition})
        rows = visit.get("register")["receipts"]
        check(again == record and refused == 400 and rejected == 422 and len(rows) == 1, "原子签收边界有误")
        return {"one_receipt": len(rows), "invalid_packet": refused, "unqualified": rejected}
    if name == "original":
        saved = visit.get("original/" + record["packet_id"])
        status, _ = visit.request("original/" + "0" * 64)
        check(saved == first and status == 404, "原件取回不符")
        return {"original_bytes": len(saved), "missing": status}
    if name == "register":
        twin = visit.post("publish", {**b, **condition})
        rows = visit.get("register?wave_id=" + record["wave_id"])["receipts"]
        other = visit.get("register?wave_id=" + "0" * 64)["receipts"]
        check(twin["packet_id"] != record["packet_id"] and len(rows) == 2 and not other, "时序摘要目录不符")
        return {"equivalent_encodings": [item["version"] for item in rows], "other": len(other)}
    if name == "verify":
        passed = visit.post("verify", {**a, "receipt": record})
        status, reason = visit.request("verify", {**b, "receipt": record})
        check(passed["verified"] and status == 422, "交回件身份边界不符")
        return {"verified": passed["verified"], "equal_wave_other_packet": reason["error"]["code"]}
    if name == "receipt":
        read = visit.get("receipt/" + record["receipt_id"])
        status, _ = visit.request("receipt/" + "0" * 64)
        check(read == record and status == 404, "收条读取不符")
        return {"receipt": read["receipt_id"][:12], "missing": status}
    raise ValueError(name)


def main():
    parser = argparse.ArgumentParser(description="用隔离存档复核光闸谱操作")
    parser.add_argument("workflow", choices=("all", *WORKFLOWS))
    args = parser.parse_args()
    chosen = WORKFLOWS if args.workflow == "all" else (args.workflow,)
    for name in chosen:
        with TemporaryDirectory(prefix="gatefolia-rehearsal-") as root:
            vault = Vault(Path(root) / "shelf.sqlite3")
            with Desk(("127.0.0.1", 0), vault) as server:
                worker = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
                worker.start()
                try:
                    results = run(Visit(f"http://127.0.0.1:{server.server_port}"), name)
                    print(json.dumps({"workflow": name, **results}, ensure_ascii=False))
                finally:
                    server.shutdown()
                    worker.join()


if __name__ == "__main__":
    main()
