"""Run a bounded desk handover using the normal HTTP interface and sample artifacts."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from .contracts import binary, packet
from .server import Desk
from .vault import Vault
from .visit import Visit

WORKFLOWS = ("issue", "intake", "scope", "compare", "convert", "qualify", "publish", "original", "register", "verify", "receipt")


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
        cases = (
            ("ladder", 2, 2, "signable"),
            ("ladder", 1, 2, "pending"),
            ("together", 1, 2, "must-violate"),
            ("abut", 1, 2, "pending"),
            ("overlap", 1, 2, "must-violate"),
            ("threshold", 1, 3, "signable"),
            ("threshold", 1, 4, "must-violate"),
            ("brim", 1, 2, "signable"),
        )
        outcomes = []
        for sample, parallel, dark, expected in cases:
            entry = {"packet": binary(visit.get(f"sample/{sample}?version=2")),
                     "parallel": parallel, "dark": dark}
            result = visit.post("qualification", entry)
            verdict = result["qualification"]
            check(verdict["verdict"] == expected, f"{sample} 结论应为 {expected}")
            outcome = {"sample": sample, "verdict": verdict["verdict"],
                       "counts": verdict["counts"]}
            if verdict["verdict"] == "pending":
                replayed = []
                for witness in verdict["witnesses"]:
                    replay = visit.post("qualification", {**entry, "offsets": witness["offsets"]})
                    check(replay["mode"] == "replay"
                          and replay["qualification"]["passed"] == (witness["kind"] == "pass"),
                          f"{sample} 待复验例子重放不符")
                    replayed.append({"kind": witness["kind"], "offsets": witness["offsets"],
                                     "passed": replay["qualification"]["passed"],
                                     "first": replay["qualification"]["first"]})
                outcome["replayed"] = replayed
            if verdict["verdict"] == "must-violate":
                coverage = verdict["coverage"]
                check(coverage["complete"] and coverage["counts"]["violating"] == verdict["combinations"]
                      and len(coverage["examples"]) == 2, "必违规覆盖范围不完整")
                collected = []
                for example in coverage["examples"]:
                    replay = visit.post("qualification", {**entry, "offsets": example["offsets"]})
                    got = replay["qualification"]
                    check(replay["mode"] == "replay" and not got["passed"] and got["first"]["tick"] == example["tick"],
                          "必违规例子重放不符")
                    collected.append({"offsets": example["offsets"], "tick": example["tick"],
                                      "rule": example["rule"], "lanes": got["first"].get("lanes")})
                lo, hi = coverage["first_violation_ticks"]
                check(all(lo <= item["tick"] <= hi for item in collected), "例子超出结论覆盖的拍位")
                outcome["coverage"] = {"combinations": coverage["combinations"],
                                       "digest": coverage["digest"][:16],
                                       "first_violation_ticks": coverage["first_violation_ticks"],
                                       "examples": collected}
            if verdict["extensions"]:
                outcome["extensions"] = verdict["extensions"]
            outcomes.append(outcome)
        return {"outcomes": outcomes}
    condition = {"parallel": 2, "dark": 3}
    record = visit.post("publish", {**a, **condition})
    if name == "publish":
        again = visit.post("publish", {**a, **condition})
        bad = binary(visit.get("sample/ladder?version=2&fault=inner"))
        refused, _ = visit.request("publish", {"packet": bad, **condition})
        incompatible = binary(visit.get("sample/close-return?version=2"))
        rejected, _ = visit.request("publish", {"packet": incompatible, **condition})
        rows = visit.get("register")["receipts"]
        check(again == record and refused == 400 and rejected == 422 and len(rows) == 1, "原子签收边界有误")
        check(record["phase"]["verdict"] == "signable" and record["schema"] == 2, "收条未记录偏移结论")
        return {"one_receipt": len(rows), "invalid_packet": refused, "unqualified": rejected,
                "phase": record["phase"]["verdict"], "schema": record["schema"]}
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
        replay = visit.post("qualification", {**a, **condition, "offsets": record["phase"]["witness"]["offsets"]})
        check(replay["qualification"]["passed"], "收条记录的偏移组合不能独立复算")
        return {"verified": passed["verified"], "phase": passed["phase"],
                "witness_offsets": record["phase"]["witness"]["offsets"],
                "equal_wave_other_packet": reason["error"]["code"]}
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
