"""Run a bounded desk handover using the normal HTTP interface and sample artifacts."""
import argparse
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from . import handover_samples
from .codec import encode
from .contracts import binary, packet
from .server import Desk
from .vault import Vault
from .visit import Visit

WORKFLOWS = ("issue", "intake", "scope", "compare", "convert", "qualify", "publish",
             "original", "register", "verify", "receipt", "handover", "handover-stress")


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
    if name == "receipt":
        read = visit.get("receipt/" + record["receipt_id"])
        status, _ = visit.request("receipt/" + "0" * 64)
        check(read == record and status == 404, "收条读取不符")
        return {"receipt": read["receipt_id"][:12], "missing": status}
    if name in ("handover", "handover-stress"):
        return run_handover(visit, name)
    raise ValueError(name)


def run_handover(visit, name):
    if name == "handover-stress":
        return run_handover_stress(visit)
    results = {"versions": []}
    last_good = None
    for version in (1, 2):
        raw = handover_samples.demo_packet(version)
        body = handover_samples.request_body(True, version)
        # 触发边沿单独查询，值班员不取回成品也能核对触发时刻。
        probe = visit.post("handover", {**body, "probe": "triggers", "packet": binary(raw)})
        check(probe["triggers"] and all(t["time_us"] == t["target_time_us"] for t in probe["triggers"]),
              "触发边沿查询未保持原样")
        # 最近拍取整演示：朴素策略越过暗隔限制。
        nearest = visit.post("handover", {**body, "probe": "nearest", "packet": binary(raw)})
        check(nearest["nearest_passes"] is False and nearest["nearest_qualification"]["first"]["rule"] == "dark",
              "最近拍取整应越过暗隔限制")
        # 第一次交接：收紧容差，无可交件，返回带源边沿定位的阻断依据。
        blocked_body = handover_samples.request_body(False, version)
        status, payload = visit.request("handover", {**blocked_body, "packet": binary(raw)})
        check(status == 422 and payload["blocked"] is True, "无解交接未返回阻断")
        block = payload["block"]
        check(block["code"] == "dark_blocked" and block["edges"]
              and all("locator" in edge and edge["locator"]["format"] == ("edge-table" if version == 1 else "bit-plane")
                      for edge in block["edges"]), "阻断依据缺少源边沿定位")
        # 无解后保留前一张已核件：上一版的合格成品仍可独立复读。
        if last_good is not None:
            retained = visit.post("intake", {"packet": last_good})
            check(retained["tick_us"] == 30, "无解后未能保留前一张已核件")
        # 第二次交接：同一入口放宽同一条非触发边沿，得到可行成品。
        good = visit.post("handover", {**body, "packet": binary(raw)})
        check(good["qualification"]["passed"] and good["duration_us"] == 360, "宽松交接未出合格成品")
        # 成品按所选格式独立读回。
        reread = visit.post("intake", {"packet": good["packet"]})
        check(reread["version"] == version and reread["tick_us"] == 30 and reread["ticks"] == 12,
              "成品不能按所选格式独立读回")
        # 逐条边沿物理时刻账：触发边沿零位移，每条变动可追到源边沿。
        check(all(m["trigger"] <= (not m["moved"]) for m in good["moves"]), "触发边沿出现位移")
        check(all("locator" in m for m in good["moves"]), "边沿时刻账缺少源定位")
        last_good = good["packet"]
        results["versions"].append({
            "version": version,
            "nearest_first": nearest["nearest_qualification"]["first"],
            "block_code": block["code"],
            "block_edges": [edge["source_tick"] for edge in block["edges"]],
            "moved_edges": [m["source_tick"] for m in good["moves"] if m["moved"]],
            "triggers": [t["source_tick"] for t in good["triggers"]],
        })
    return results


def run_handover_stress(visit):
    outcomes = {}
    for label, builder, request_builder in (
        ("feasible", handover_samples.stress_program_feasible, handover_samples.stress_request_feasible),
        ("blocked", handover_samples.stress_program_blocked, handover_samples.stress_request_blocked),
    ):
        program = builder()[0] if label == "blocked" else builder()
        for version in (1, 2):
            raw = encode(program, version)
            body = request_builder(version)
            started = time.perf_counter()
            status, payload = visit.request("handover", {**body, "packet": binary(raw)})
            elapsed = time.perf_counter() - started
            check(elapsed <= 2.0, f"{label} v{version} 用时 {elapsed:.3f}s 超过 2 秒")
            if label == "feasible":
                check(status == 200 and payload["qualification"]["passed"], "满规模可行件未出成品")
                outcomes[f"{label}-v{version}"] = {"elapsed_s": round(elapsed, 4),
                                                    "target_ticks": payload["target_clock"]["ticks"]}
            else:
                check(status == 422 and payload["blocked"] is True, "满规模阻断件未阻断")
                outcomes[f"{label}-v{version}"] = {"elapsed_s": round(elapsed, 4),
                                                    "block_code": payload["block"]["code"]}
    return {"limit_s": 2.0, **outcomes}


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
