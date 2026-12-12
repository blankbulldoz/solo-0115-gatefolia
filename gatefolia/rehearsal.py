"""Run a bounded desk handover using the normal HTTP interface and sample artifacts."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter

from . import readback_samples
from .contracts import binary, packet
from .server import Desk
from .vault import Vault
from .visit import Visit

WORKFLOWS = ("issue", "intake", "scope", "compare", "convert", "qualify", "publish", "original",
             "register", "verify", "receipt", "readback")


def check(holds, label):
    if not holds:
        raise RuntimeError(label)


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
    if name == "readback":
        return readback(visit)
    if name == "receipt":
        read = visit.get("receipt/" + record["receipt_id"])
        status, _ = visit.request("receipt/" + "0" * 64)
        check(read == record and status == 404, "收条读取不符")
        return {"receipt": read["receipt_id"][:12], "missing": status}
    raise ValueError(name)


def readback(visit):
    sheet = visit.get("readback-sample/campaign")
    plan = sheet["packet"]
    started = perf_counter()
    first = visit.post("readback", {"packet": plan, "readback": "campaign", "segments": sheet["segments"]})
    elapsed = round((perf_counter() - started) * 1000, 1)
    check(first["signoff"]["eligible"], "干净回读应可签收")
    check(first["signoff"]["totals"]["cells"] == 8 * 65_536, "覆盖格数不符")
    check(all(row["agreed"] == 65_536 for row in first["lanes_detail"]), "每路应全部吻合")

    disputed = visit.get("readback-sample/disputed")
    conflict = visit.post("readback", {"packet": plan, "readback": "dispute",
                                       "segments": disputed["segments"]})
    lane, tick = readback_samples.CONFLICT_AT
    row = conflict["lanes_detail"][lane]
    check(conflict["signoff"]["reasons"] == ["conflict"] and row["first_conflict"]["tick"] == tick,
          "相反观测未落到首差格")
    readings = sorted(item["reading"] for item in row["first_conflict"]["observations"])
    check(readings == ["r0", "r1"], "冲突应同时指到两份来源")

    late = visit.post("readback", {"packet": plan, "readback": "dispute", "revision": 1,
                                   "segments": visit.get("readback-sample/late")["segments"]})
    check(late["signoff"]["reasons"] == ["conflict"] and not late["replaced"],
          "无关迟到片段不应解除冲突")

    fixed = visit.post("readback", {"packet": plan, "readback": "dispute", "revision": 1,
                                    "segments": visit.get("readback-sample/replacement")["segments"]})
    check(fixed["replaced"] == ["r0"], "替换单应明确替换旧读数")
    check(fixed["signoff"]["reasons"] == ["coverage_incomplete"], "漏读的零应留在待核格")
    lane, low, high = readback_samples.GAP_AT
    pending = fixed["lanes_detail"][lane]["first_pending"]
    check(pending["tick"] == low and pending["range"] == [low, high], "首缺位置不符")
    check(pending["before"]["reading"] == "r0b" and pending["after"]["reading"] == "r0b",
          "首缺旁证应指到相邻片段")

    old = visit.post("readback-replay", {"packet": plan, "readback": "dispute", "revision": 1})
    check(old["matched"] and old["replayed_signoff"]["reasons"] == ["conflict"],
          "旧结论不能按原片段重走")
    new = visit.post("readback-replay", {"packet": plan, "readback": "dispute", "revision": 3})
    check(new["matched"] and new["replayed_signoff"]["reasons"] == ["coverage_incomplete"],
          "新结论不能按原片段重走")

    null = {"reading": "x", "source": "采集机丙", "start": 0, "ticks": 8,
            "state": "", "valid": ""}
    bad = visit.post("readback", {"packet": plan, "readback": "partial",
                                  "segments": [null, *sheet["segments"][:1]]})
    check([item["code"] for item in bad["rejected"]] == ["segment_plane"]
          and bad["signoff"]["totals"]["agreed"] == sheet["segments"][0]["ticks"] * 8,
          "无效片段影响了已过关范围")

    status, reason = visit.request("readback-signoff", {"packet": plan, "readback": "dispute",
                                                       "revision": 1, "parallel": 8, "dark": 0})
    check(status == 422 and reason["error"]["code"] == "readback_unresolved", "待核结论不得签收")
    issued = visit.post("readback-signoff", {"packet": plan, "readback": "campaign",
                                             "parallel": 8, "dark": 0})
    return {"elapsed_ms": elapsed, "server_ms": first["elapsed_ms"],
            "cells": first["signoff"]["totals"]["cells"], "conflict": row["first_conflict"]["tick"],
            "pending": pending["range"], "replacement": fixed["replaced"],
            "receipt": issued["receipt"]["receipt_id"][:12]}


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
