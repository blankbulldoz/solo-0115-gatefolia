"""Run a bounded desk handover using the normal HTTP interface and sample artifacts."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from .contracts import binary, packet
from .diagnosis import INTERVAL_LIMIT
from .server import Desk
from .vault import Vault
from .visit import Visit

WORKFLOWS = ("issue", "intake", "scope", "compare", "convert", "qualify", "publish", "original", "register", "verify", "receipt", "diagnosis")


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
    if name == "diagnosis":
        return run_diagnosis(visit)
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


def run_diagnosis(visit):
    findings = {}

    # 对照一：校验正确、中间有重复拍号的边沿表。只允许引用坏记录前的好记录。
    dup = binary(visit.get("sample/ladder?version=1&fault=dup-edge"))
    status, result = visit.request("intake", {"packet": dup})
    check(status == 400, "重复拍号原件没有拒收")
    error = result["error"]
    evidence = error.get("evidence")
    check(error["code"] == "edge_order" and evidence is not None, "重复拍号缺少内层实据")
    check(evidence["outer_checks"] == "length_and_crc_passed", "实据未声明外层已过")
    check(all(lane["status"] == "verified_prefix" for lane in evidence["lanes"]), "边沿表不应出现整路待查")
    for lane in evidence["lanes"]:
        # 每个区间的依据都落在坏记录之前的连续字节内，且未知起点一致
        check(lane["unknown_from_tick"] == evidence["unknown_from_tick"], "各路未知起点不一致")
        check(all(span is None or span[1] <= evidence["evidence_byte_span"][1]
                  for span in (item["byte_span"] for item in lane["intervals"])), "引用了坏记录之后的字节")
    # 坏记录是第 4 条（索引 3），前三拍边沿已连续验证；最后好边沿在第 11 拍，可核对到第 12 拍前
    check(evidence["unknown_from_tick"] == 12 and evidence["evidence_byte_span"] == [20, 35], "边沿表实据边界有误")
    findings["edge_duplicate"] = {"code": error["code"], "offset": error["offset"],
                                  "unknown_from": evidence["unknown_from_tick"]}

    # 对照二：只有一路未用尾位错误的位平面。故障路整路待查，其余路完整给区间。
    tail = binary(visit.get("sample/ladder?version=2&fault=tail-bit"))
    status, result = visit.request("intake", {"packet": tail})
    check(status == 400, "尾位错误原件没有拒收")
    evidence = result["error"].get("evidence")
    check(result["error"]["code"] == "pad_bits" and evidence is not None, "尾位故障缺少内层实据")
    lanes = evidence["lanes"]
    check(lanes[0]["status"] == "unknown_lane" and lanes[0]["intervals"] == [], "故障路没有整路待查")
    check(all(lane["status"] == "verified_prefix" and lane["verified_ticks"] == [0, 29]
              for lane in lanes[1:]), "完好路没有给出全谱区间")
    check(evidence["verified_ticks_until"] is None, "存在故障路时不应给整体已核终点")
    findings["plane_tail_bit"] = {"code": result["error"]["code"], "offset": result["error"]["offset"],
                                  "unknown_lane": 0, "verified_lanes": [lane["lane"] for lane in lanes[1:]]}

    # 两个对照原件再改成 CRC 错误：详情必须收回所有内推结论。
    crc_cases = (("sample/ladder?version=1&fault=dup-edge-crc", "dup-edge-crc"),
                 ("sample/ladder?version=2&fault=tail-bit-crc", "tail-bit-crc"))
    for route, label in crc_cases:
        status, result = visit.request("intake", {"packet": binary(visit.get(route))})
        error = result["error"]
        check(status == 400 and error["code"] == "checksum", f"{label} 未按校验不符拒收")
        check("evidence" not in error, f"{label} 仍泄露内层实据")
    findings["crc_withdraws_inner"] = [label for _, label in crc_cases]

    # 长度缺失同样不承诺内层正确性。
    status, result = visit.request("intake", {"packet": binary(visit.get("sample/ladder?version=1&fault=short"))})
    check(status == 400 and "evidence" not in result["error"], "截断件泄露了内层实据")
    findings["truncated_no_evidence"] = result["error"]["code"]

    # 近上限坏件：每路最多 16 个区间，并显式说明是否还有区间可查。
    near_packet = binary(_near_limit_bad_packet())
    status, result = visit.request("intake", {"packet": near_packet})
    check(status == 400, "近上限坏件没有拒收")
    evidence = result["error"]["evidence"]
    check(evidence["interval_limit"] == INTERVAL_LIMIT, "近上限详情没有套用区间上限")
    check(all(lane["interval_returned"] <= INTERVAL_LIMIT for lane in evidence["lanes"]), "返回区间超过上限")
    check(evidence["more_intervals_available"] is True, "未说明还有区间可查")
    check(any(lane["interval_total"] > INTERVAL_LIMIT for lane in evidence["lanes"]), "近上限件区间总数异常")
    findings["near_limit"] = {"limit": INTERVAL_LIMIT,
                              "returned": [lane["interval_returned"] for lane in evidence["lanes"]],
                              "more_available": evidence["more_intervals_available"]}

    # 拒收不留档：登记目录仍为空。
    check(visit.get("register")["receipts"] == [], "拒收诊断被写入存档")
    findings["archived"] = False
    return findings


def _near_limit_bad_packet():
    """构造接近 327,704 字节上限、中段带重复拍号的 V1 坏件。"""
    from .codec import encode
    from .envelope import read, write
    from .geometry import Clock
    from .program import Program

    clock = Clock(2, 20, 65000)
    wave = bytes(t % 4 for t in range(clock.ticks))
    clean = encode(Program(clock, wave), 1)
    body = bytearray(read(clean).body)
    target = 2000
    body[target * 5:target * 5 + 4] = body[(target - 1) * 5:(target - 1) * 5 + 4]
    return write(1, clock, bytes(body))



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
