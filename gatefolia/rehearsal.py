"""Run a bounded desk handover using the normal HTTP interface and sample artifacts."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from . import page_demos, paging
from .contracts import binary, packet
from .server import Desk
from .vault import Vault
from .visit import Visit

WORKFLOWS = ("issue", "intake", "scope", "compare", "convert", "qualify", "publish", "original",
             "register", "verify", "receipt", "paging")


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
    if name == "paging":
        return _paging(visit)
    raise ValueError(name)


def _paging(visit):
    from . import edges
    from .identity import wave_identity
    from .pageinbox import Inbox
    from .policy import Policy
    from .qualification import qualify

    report = {}
    for label, builder in (("long_open", page_demos.long_open), ("dense_flip", page_demos.dense_flip)):
        program = builder()
        frames = paging.paginate(program)
        check(all(len(frame) == paging.PAGE_BYTES for frame in frames), "页长不是 1024 字节")
        check(paging.parse_page(frames[0]).view()["start"] == 0, "首页拍区间起点有误")
        # 单页独立可核对：组标识、拍区间、开闸状态。
        alone = paging.parse_page(frames[0])
        check(alone.group_id == paging.group_identity(program), "单页无法核对页组标识")
        check(bytes(alone.wave) == bytes(program.wave[:alone.end]), "单页净荷与对应拍段不符")
        # 乱序交回，且夹带完全相同的重发页。
        shuffled = list(reversed(frames)) + [frames[0]]
        result = visit.post("page-check", {"pages": [binary(frame) for frame in shuffled]})
        check(result["assembled"] and result["page_count"] == len(frames), "乱序完整页组未复原")
        check(result["duplicates"] == 1, "完全相同的重发页没有被识别为同一页")
        check(result["wave_id"] == wave_identity(program), "复原时序摘要与原谱不一致")
        check(result["restored_ticks"] == program.clock.ticks, "复原拍数与原谱不一致")
        # 复原后资格核验结果与原谱一致。
        restored = Inbox()
        for frame in frames:
            restored.feed(frame)
        policy = Policy(program.clock.lanes, 0)
        check(qualify(restored.assemble(), policy) == qualify(program, policy), "复原后资格核验与原谱不一致")
        report[label] = {"pages": len(frames), "duplicates": result["duplicates"],
                         "wave_match": result["wave_id"] == wave_identity(program)}

    # 跨页长开闸：每个页边界的电平与边沿都与原谱一致，边界上没有额外开闸。
    long = page_demos.long_open()
    long_frames = paging.paginate(long)
    width = paging.PAYLOAD_BYTES
    for boundary in (width, width * 2):
        left_page = paging.parse_page(long_frames[boundary // width - 1])
        right_page = paging.parse_page(long_frames[boundary // width])
        check(left_page.wave[-1] == long.wave[boundary - 1] and right_page.wave[0] == long.wave[boundary],
              "页边界电平与原谱不符")
        check((left_page.wave[-1] != right_page.wave[0]) == (long.wave[boundary - 1] != long.wave[boundary]),
              "页边界多出一次开闸")
    inbox = Inbox()
    for frame in long_frames:
        inbox.feed(frame)
    check(len(edges.encode(inbox.assemble().wave)) == len(edges.encode(long.wave)), "复原后边沿数与原谱不一致")
    # 末拍不满整字节：最后一页声明的拍区间与掩码都在谱内。
    dense = page_demos.dense_flip()
    dense_frames = paging.paginate(dense)
    tail = paging.parse_page(dense_frames[-1])
    check(dense.clock.ticks % 8 == 3, "dense 谱末拍应不满整字节")
    check(tail.end == dense.clock.ticks and len(tail.wave) == dense.clock.ticks % width,
          "末页拍区间长度有误")

    base = [binary(frame) for frame in long_frames]
    # 缺页：抽掉中间一页，已收合法页仍可核对，整组不可签收。
    missing = base[:1] + base[2:]
    status, result = visit.request("page-check", {"pages": missing})
    check(status == 422 and result["error"]["code"] == "page_missing", "缺页未被指出")
    check(1 in result["error"]["detail"]["missing"], "缺页位置没有具体指出")
    check(len(result["error"]["detail"]) >= 1, "缺口细节缺失")
    # 先前合法页仍可单独核对。
    held = paging.parse_page(packet(base[0])).view()
    check(held["end"] == paging.PAYLOAD_BYTES, "已收合法页无法独立核对")

    # 同位置异内容：复制一份谱并改动一拍，替换同序号页。
    # 正常页先到成为锚点并占用序号 0，同序号的篡改页后到，精确报告同位置冲突。
    altered = bytearray(long.wave)
    altered[10] ^= 0x01
    from .program import Program
    rival_frames = paging.paginate(Program(long.clock, bytes(altered)))
    conflict = base + [binary(rival_frames[0])]
    status, result = visit.request("page-check", {"pages": conflict})
    check(status == 422 and result["error"]["code"] == "page_conflict", "同位置异内容未冲突拒收")
    check(result["error"]["detail"]["faults"][0]["index"] == 0, "冲突页位置没有指出")

    # 串组：先建立 dense 单页组锚点，再混入 long 谱未占用序号的页。
    dense_base = [binary(frame) for frame in dense_frames]
    foreign = dense_base + [binary(long_frames[2])]
    status, result = visit.request("page-check", {"pages": foreign})
    check(status == 422 and result["error"]["code"] == "foreign_group", "串组页未被拒绝")
    check(result["error"]["detail"]["foreign"][0]["index"] == 2, "串组页位置没有指出")

    # 校验坏页：翻转页帧一个字节。
    broken = bytearray(packet(base[1]))
    broken[100] ^= 0x01
    status, result = visit.request("page-check", {"pages": [base[0], binary(bytes(broken)), base[2]]})
    check(status == 422 and result["error"]["code"] in ("page_checksum", "page_payload_checksum"),
          "校验坏页未被指出")
    check(result["error"]["detail"]["faults"][0]["offset"] in (52, paging.FRAME_CRC_AT), "坏页偏移未定位")

    # 长度非法页：缓存只收 1024 字节，短页直接判坏。
    short = packet(base[0])[:512]
    status, result = visit.request("page-check", {"pages": [binary(short)]})
    check(status == 422 and result["error"]["code"] == "page_length", "非定长页未拒收")
    report["guards"] = {"missing": 1, "conflict": 1, "foreign": 1, "bad_crc": 1, "bad_length": 1}
    return report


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
