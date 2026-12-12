"""Run a bounded desk handover using the normal HTTP interface and sample artifacts."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from time import perf_counter

from .codec import encode
from .contracts import binary, packet
from .geometry import Clock
from .program import Program
from .server import Desk
from .vault import Vault
from .visit import Visit

WORKFLOWS = ("issue", "intake", "scope", "compare", "convert", "qualify", "publish",
             "original", "register", "verify", "receipt", "splice")


def check(holds, label):
    if not holds:
        raise RuntimeError(label)


def full_size_pair():
    """A deterministic 65,536-tick, 8-lane pair with long fully closed runs."""
    ticks, lanes = 65_536, 8

    def wave(seed):
        body = bytearray(ticks)
        for tick in range(ticks):
            step = (tick * seed + tick // 37) % 23
            if step in (17, 18, 19):
                body[tick] = 1 << (tick % lanes)
            elif step == 22:
                body[tick] = 0xF3
        return bytes(body)

    clock = Clock(lanes, 1_000, ticks)
    return encode(Program(clock, wave(3)), 1), encode(Program(clock, wave(5)), 2)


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
    if name == "splice":
        first = visit.get("sample/shift-a?version=1")
        second = visit.get("sample/shift-b?version=2")
        base = {"packet": binary(first), "reference": binary(second),
                "parallel": 1, "dark": 3, "version": 2}
        wide = visit.post("splice", {**base, "start": 0, "end": 29})
        narrow = visit.post("splice", {**base, "start": 17, "end": 18})
        status, short = visit.request("splice", {**base, "start": 8, "end": 9})
        status_closed, closed = visit.request("splice", {**base, "start": 0, "end": 2})
        status_version, _ = visit.request("splice", {**base, "start": 0, "end": 29, "version": 3})
        check(status_version == 400, "无效目标格式未拒收")
        seam = wide["splice"]
        made = packet(wide["packet"])
        reread = visit.post("intake", {"packet": wide["packet"]})
        first_id = visit.post("intake", {"packet": binary(first)})["packet_id"]
        second_id = visit.post("intake", {"packet": binary(second)})["packet_id"]
        check(seam["tick"] == 17 and narrow["splice"]["tick"] == 17,
              "最早换点或收窄区间有误")
        check(status == 422 and short["error"]["details"]["rule"] == "dark",
              "缩短暗隔的换点没有拒收")
        check(status_closed == 422 and closed["error"]["details"]["rule"] == "seam_closed",
              "无全闭接缝时未拒收")
        check(seam["segments"][0]["packet_id"] == first_id
              and seam["segments"][1]["packet_id"] == second_id, "接缝记录对不回原件")
        check(seam["segments"][0]["end"] == seam["tick"] == seam["segments"][1]["start"]
              and seam["segments"][0]["start"] == 0
              and seam["segments"][1]["end"] == 29, "接缝两侧半开区间没有首尾相接")
        check(all(item["output_mask"] == 0 for item in seam["closed_ticks"]),
              "换点两侧并非全闭")
        check(len(made) == 40 and reread["packet_id"] == wide["packet_id"],
              "成品复读或字节长度不符")

        large_first, large_second = full_size_pair()
        wide_range = {"packet": binary(large_first), "reference": binary(large_second),
                      "start": 0, "end": 65_536, "parallel": 8, "dark": 2, "version": 2}
        started = perf_counter()
        status_large, large = visit.request("splice", wide_range)
        elapsed = perf_counter() - started
        check(status_large == 200 and large["splice"]["candidates"]["examined"] == 1
              and large["splice"]["tick"] == 1,
              "全区间候选在最大源件上没有取到最早换点")
        tight = {"packet": binary(large_first), "reference": binary(large_second),
                 "start": 0, "end": 65_536, "parallel": 8, "dark": 50, "version": 2}
        tight_started = perf_counter()
        status_tight, scan = visit.request("splice", tight)
        scan_elapsed = perf_counter() - tight_started
        check(status_tight == 422 and scan["error"]["details"]["examined"] > 30_000,
              "全区间候选没有在最大源件上逐拍扫描")
        check(max(elapsed, scan_elapsed) < 2,
              f"最大源件接缝用时 {max(elapsed, scan_elapsed):.3f} 秒超过 2 秒")
        return {"tick": seam["tick"], "narrowed_tick": narrow["splice"]["tick"],
                "seam_id": seam["seam_id"][:12],
                "short_gap": short["error"]["details"],
                "no_closed_seam": closed["error"]["details"],
                "bad_version": status_version, "wire_bytes": len(made),
                "full_ticks": 65_536, "full_tick": large["splice"]["tick"],
                "full_examined": large["splice"]["candidates"]["examined"],
                "scan_tick": scan["error"]["details"]["tick"],
                "scan_examined": scan["error"]["details"]["examined"],
                "full_seconds": round(max(elapsed, scan_elapsed), 3)}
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
