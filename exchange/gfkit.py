#!/usr/bin/env python3
"""光闸谱离线交换工具包（仅依赖 Python 3.10+ 标准库）。

本子程序与工位 gatefolia 的包络/两代正文/拒收顺序同构，但完全独立，
可在没有工位代码、没有数据库的机器上重建并复核全套兼容样件。

子命令：
  build     在空目录重建全部样件字节、偏移注释图与 expected.json
  verify    对已生成目录逐字节、逐拒收、逐拍、逐收条隔离地复核
  print     向标准输出重算 expected.json（内容与 build 写入的一致）

约定：所有多字节整数小端；拒收偏移为原件首处错误的零基字节偏移。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import sys
import tarfile
from dataclasses import dataclass
from pathlib import Path
from struct import Struct
from zlib import crc32

# ---- 与协议公开常量保持一致 -------------------------------------------------
MAGIC = b"GFOL"
HEADER_BYTES = 20
TRAILER_BYTES = 4
EDGE_BYTES = 5
MAX_LANES = 8
MAX_TICKS = 65_536
MAX_TICK_US = 1_000_000
MAX_PACKET = HEADER_BYTES + EDGE_BYTES * MAX_TICKS + TRAILER_BYTES  # 327704
HEADER = Struct("<4sBBHIII")
EDGE = Struct("<IB")
CRC = Struct("<I")
TICK_US = 500  # 本套样件统一单拍微秒


class Rejected(Exception):
    """对应工位 Rejected：code 与零基 offset 与生产实现逐项对齐。"""

    def __init__(self, code: str, offset: int):
        super().__init__(code)
        self.code = code
        self.offset = offset

    def view(self) -> dict:
        return {"code": self.code, "offset": self.offset}


# ---- 时轴几何 ---------------------------------------------------------------
@dataclass(frozen=True)
class Clock:
    lanes: int
    tick_us: int
    ticks: int

    def __post_init__(self):
        for value, limit, label, offset in (
            (self.lanes, MAX_LANES, "lanes", 5),
            (self.tick_us, MAX_TICK_US, "tick_us", 8),
            (self.ticks, MAX_TICKS, "ticks", 12),
        ):
            if type(value) is not int or not 1 <= value <= limit:
                raise Rejected("clock_bounds", offset)

    @property
    def active_bits(self) -> int:
        return (1 << self.lanes) - 1

    @property
    def plane_bytes(self) -> int:
        return (self.ticks + 7) // 8


@dataclass(frozen=True)
class Program:
    clock: Clock
    wave: bytes  # 每拍一个闸位掩码字节


# ---- 包络（外层）：与 gatefolia.envelope 同序 -------------------------------
def envelope_write(version: int, clock: Clock, body: bytes) -> bytes:
    wire = HEADER.pack(MAGIC, version, clock.lanes, 0, clock.tick_us,
                       clock.ticks, len(body)) + body
    return wire + CRC.pack(crc32(wire))


def envelope_read(raw: bytes):
    length = len(raw)
    if length > MAX_PACKET:
        raise Rejected("packet_limit", MAX_PACKET)
    if length < HEADER_BYTES:
        raise Rejected("short_header", length)
    magic, version, lanes, flags, tick_us, ticks, size = HEADER.unpack_from(raw)
    if magic != MAGIC:
        raise Rejected("magic", 0)
    if version not in (1, 2):
        raise Rejected("version", 4)
    if flags:
        raise Rejected("reserved", 6)
    clock = Clock(lanes, tick_us, ticks)
    if size > MAX_PACKET - HEADER_BYTES - TRAILER_BYTES:
        raise Rejected("declared_limit", 16)
    crc_at = HEADER_BYTES + size
    expected = crc_at + TRAILER_BYTES
    if length != expected:
        raise Rejected("truncated" if length < expected else "trailing",
                       min(length, expected))
    if crc32(memoryview(raw)[:crc_at]) != CRC.unpack_from(raw, crc_at)[0]:
        raise Rejected("checksum", crc_at)
    return version, clock, memoryview(raw)[HEADER_BYTES:crc_at]


# ---- V1 边沿表 --------------------------------------------------------------
def edges_encode(wave: bytes) -> bytes:
    out = bytearray()
    previous = 0
    for tick, level in enumerate(wave):
        if level != previous:
            out.extend(EDGE.pack(tick, level ^ previous))
            previous = level
    return bytes(out)


def edges_decode(clock: Clock, body: memoryview) -> bytes:
    if len(body) % EDGE_BYTES:
        raise Rejected("partial_edge", HEADER_BYTES + len(body))
    wave = bytearray(clock.ticks)
    after = 0
    previous = -1
    mask = 0
    for index, (tick, change) in enumerate(EDGE.iter_unpack(body)):
        offset = HEADER_BYTES + index * EDGE_BYTES
        if tick >= clock.ticks or tick <= previous:
            raise Rejected("edge_order", offset)
        if not change or change & ~clock.active_bits:
            raise Rejected("edge_mask", offset + 4)
        wave[after:tick] = bytes((mask,)) * (tick - after)
        mask ^= change
        previous = after = tick
    wave[after:] = bytes((mask,)) * (clock.ticks - after)
    return bytes(wave)


# ---- V2 位平面 --------------------------------------------------------------
def planes_encode(clock: Clock, wave: bytes) -> bytes:
    width = clock.plane_bytes
    body = bytearray(width * clock.lanes)
    for tick, level in enumerate(wave):
        while level:
            low = level & -level
            lane = low.bit_length() - 1
            body[lane * width + tick // 8] |= 1 << (tick % 8)
            level ^= low
    return bytes(body)


def planes_decode(clock: Clock, body: memoryview) -> bytes:
    width = clock.plane_bytes
    expected = width * clock.lanes
    if len(body) != expected:
        raise Rejected("plane_size", HEADER_BYTES + min(expected, len(body)))
    used = clock.ticks % 8
    if used:
        for tail in range(width - 1, expected, width):
            if body[tail] >> used:
                raise Rejected("pad_bits", HEADER_BYTES + tail)
    wave = bytearray(clock.ticks)
    for lane in range(clock.lanes):
        lane_bit = 1 << lane
        for column in range(width):
            cell = body[lane * width + column]
            while cell:
                low = cell & -cell
                wave[column * 8 + low.bit_length() - 1] |= lane_bit
                cell ^= low
    return bytes(wave)


# ---- 组合入口 --------------------------------------------------------------
def encode(program: Program, version: int) -> bytes:
    body = edges_encode(program.wave) if version == 1 else planes_encode(program.clock, program.wave)
    return envelope_write(version, program.clock, body)


def decode(raw: bytes) -> Program:
    version, clock, body = envelope_read(raw)
    wave = edges_decode(clock, body) if version == 1 else planes_decode(clock, body)
    return Program(clock, bytes(wave))


def reject_of(raw: bytes):
    """返回拒收码与偏移；成功返回 None。"""
    try:
        decode(raw)
    except Rejected as exc:
        return exc.view()
    return None


def sha256_hex(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def wave_identity(program: Program) -> str:
    fp = hashlib.sha256(b"gatefolia-wave-v1\0" +
                        Struct("<BII").pack(program.clock.lanes,
                                            program.clock.tick_us,
                                            program.clock.ticks))
    fp.update(program.wave)
    return fp.hexdigest()


# ---- 样件波形定义 -----------------------------------------------------------
def interleave_wave() -> Program:
    """8 路 17 拍：第一路(bit0)与第八路(bit7)交错、17 拍未对齐尾、同拍换闸、空边沿正文。

    设计点：
      * 仅使用第 1 路与第 8 路交错开启，其余 6 路全程关闭；
      * 第 4 拍两路同拍切换（第八路关、第一路开）——同拍换闸，单条 V1 边沿同时改多路；
      * 第一路在第 13 拍重开并延伸到谱外（13..16 共 4 拍），第八路止于第 12 拍，
        两路最后一段长度不同 => 17 拍未对齐尾；
      * 波形在第 0 拍即为非零，且全程没有“回到全闭再变化”的空跳，
        另由 empty_wave() 单独给出空边沿/全零位平面的空正文样件。
    """
    ticks = 17
    wave = bytearray(ticks)
    lane1, lane8 = 1 << 0, 1 << 7
    for tick in range(0, 2):       # 0..1   第八路
        wave[tick] = lane8
    for tick in range(2, 4):       # 2..3   全闭（暗拍）
        wave[tick] = 0
    for tick in range(4, 8):       # 4..7   第一路
        wave[tick] = lane1
    for tick in range(8, 13):      # 8..12  第八路
        wave[tick] = lane8
    for tick in range(13, 17):     # 13..16 第一路（尾段，与第八路不对齐）
        wave[tick] = lane1
    return Program(Clock(8, TICK_US, ticks), bytes(wave))


def empty_wave() -> Program:
    """8 路 9 拍全程关闭：V1 空正文（零条边沿），V2 保留完整全零位平面。"""
    ticks = 9
    return Program(Clock(8, TICK_US, ticks), bytes(ticks))


def edge_table(program: Program) -> list[tuple[int, int]]:
    """从波形反推严格递增的 (拍号, 翻转掩码) 边沿表。"""
    table = []
    previous = 0
    for tick, level in enumerate(program.wave):
        if level != previous:
            table.append((tick, level ^ previous))
            previous = level
    return table


# ---- 坏样件构造 -------------------------------------------------------------
def build_faults(iv_p1: bytes, iv_p2: bytes, iv: Program) -> dict:
    """产出 5 个坏样件，其中 F1/F2 是同一内层越界在外层 CRC 正确/错误下的两种结果。"""
    faults: dict[str, dict] = {}

    # F1：V1 内层越界，CRC 重算正确 -> 外层放行，内层 edge_order，偏移指向越界记录拍号
    f1 = bytearray(iv_p1)
    body_start = HEADER_BYTES
    over_tick = iv.clock.ticks  # 17，越界
    f1[body_start:body_start + 4] = Struct("<I").pack(over_tick)  # 首条记录拍号 0 -> 17
    f1 = bytes(f1[:-TRAILER_BYTES]) + CRC.pack(crc32(f1[:-TRAILER_BYTES]))
    faults["F1-inner-overrun-crc-ok"] = {
        "raw": f1,
        "why": "V1 首条边沿拍号改为 17（=拍数，越界），CRC 已按改后字节重算为正确值",
        "expect": reject_of(f1),
    }

    # F2：与 F1 完全相同的内层越界，但 CRC 保持为原黄金件的（错误）值 -> 外层 checksum 先拒收
    f2 = bytearray(iv_p1)
    f2[body_start:body_start + 4] = Struct("<I").pack(over_tick)
    # 尾 4 字节刻意保留黄金件 CRC，不重算
    faults["F2-inner-overrun-crc-bad"] = {
        "raw": bytes(f2),
        "why": "与 F1 同一处内层越界，但尾部 CRC 保留黄金件旧值（外层校验错误）",
        "expect": reject_of(bytes(f2)),
    }

    # F3：截断 —— 去掉末尾 2 字节，长度缺失按收到的字节数定位
    f3 = iv_p2[:-2]
    faults["F3-truncated"] = {
        "raw": f3,
        "why": "V2 黄金件截去末尾 2 字节，实际长度小于声明长度",
        "expect": reject_of(f3),
    }

    # F4：超量尾接 —— 尾部追加 1 字节，偏移定位到声明长度之后的首字节
    f4 = iv_p2 + b"\x5a"
    faults["F4-trailing"] = {
        "raw": f4,
        "why": "V2 黄金件尾部多接 1 字节 0x5a，不允许尾接其他数据",
        "expect": reject_of(f4),
    }

    # F5：V2 内层填充位非零 —— 9 拍时每平面最后字节的高 7 位必须为零
    em_p2 = encode(empty_wave(), 2)
    f5 = bytearray(em_p2)
    width = empty_wave().clock.plane_bytes  # 2
    pad_offset = HEADER_BYTES + width - 1   # 第一路末字节 = 偏移 21
    f5[pad_offset] |= 0x80
    f5 = bytes(f5[:-TRAILER_BYTES]) + CRC.pack(crc32(f5[:-TRAILER_BYTES]))
    faults["F5-plane-pad-bits"] = {
        "raw": f5,
        "why": "V2 第一路位平面末字节置 0x80，9 拍只用低 1 位，未用高位必须为零；CRC 重算正确",
        "expect": reject_of(f5),
    }
    return faults


# ---- 偏移注释 hex 图 --------------------------------------------------------
def annotate(raw: bytes, mark: dict[int, str] | None = None, width: int = 16) -> str:
    """生成带偏移列的十六进制图；mark 中的偏移追加注释。"""
    mark = mark or {}
    lines = []
    for base in range(0, len(raw), width):
        chunk = raw[base:base + width]
        hex_part = " ".join(f"{b:02x}" for b in chunk)
        notes = [mark[off] for off in range(base, base + len(chunk)) if off in mark]
        lines.append(f"{base:04x}  {hex_part:<{width * 3 - 1}}"
                     + (f"  ; {'; '.join(notes)}" if notes else ""))
    return "\n".join(lines)


def header_marks(clock: Clock, size: int) -> dict[int, str]:
    return {
        0: "魔数 GFOL", 4: "版本", 5: "闸位数", 6: "保留 u16=0",
        8: "单拍微秒 u32", 12: "拍数 u32", 16: "正文长度 u32",
        HEADER_BYTES + size: "CRC-32 u32 起",
    }


# ---- 收条隔离复核（独立临时 SQLite，不触碰工位数据库） ----------------------
DDL = """
CREATE TABLE gatefolio_packets (
    packet_id TEXT PRIMARY KEY,
    raw BLOB NOT NULL
);
CREATE TABLE gatefolio_receipts (
    ordinal INTEGER PRIMARY KEY,
    receipt_id TEXT UNIQUE NOT NULL,
    packet_id TEXT NOT NULL REFERENCES gatefolio_packets(packet_id),
    wave_id TEXT NOT NULL,
    record BLOB NOT NULL
);
"""


def receipt_isolation_check(gold: list[bytes], bad: list[bytes]) -> dict:
    """模拟工位签收边界：仅外层与内层都通过的原件才在同一事务落库。

    拒收件不得产生任何原件行或收条行。使用独立临时库，与工位现存数据库无关。
    """
    conn = sqlite3.connect(":memory:")
    conn.executescript(DDL)
    accepted, refused = [], []
    for raw in bad:
        if reject_of(raw) is not None:
            refused.append(sha256_hex(raw)[:12])
            continue  # 拒收：不进入业务流程、不写库
    for raw in gold:
        if reject_of(raw) is None:
            pid = sha256_hex(raw)
            conn.execute("INSERT OR IGNORE INTO gatefolio_packets VALUES (?, ?)", (pid, raw))
            conn.execute(
                "INSERT OR IGNORE INTO gatefolio_receipts"
                "(receipt_id, packet_id, wave_id, record) VALUES (?, ?, ?, ?)",
                (sha256_hex(b"receipt:" + pid.encode()), pid,
                 wave_identity(decode(raw)), b"{}"),
            )
            accepted.append(pid[:12])
    conn.commit()
    packets = conn.execute("SELECT COUNT(*) FROM gatefolio_packets").fetchone()[0]
    receipts = conn.execute("SELECT COUNT(*) FROM gatefolio_receipts").fetchone()[0]
    stored = {row[0][:12] for row in conn.execute("SELECT packet_id FROM gatefolio_packets")}
    leaked = [digest for digest in refused if digest in stored]
    conn.close()
    return {
        "accepted_packet_prefix": accepted,
        "refused_packet_prefix": refused,
        "rows_packets": packets,
        "rows_receipts": receipts,
        "refused_left_no_record": not leaked and packets == len(accepted) and receipts == len(accepted),
        "leaked_prefix": leaked,
    }


# ---- 逐拍状态与对读 ---------------------------------------------------------
def per_tick_table(program: Program) -> list[dict]:
    rows = []
    for tick, mask in enumerate(program.wave):
        rows.append({
            "tick": tick,
            "time_us": [tick * program.clock.tick_us, (tick + 1) * program.clock.tick_us],
            "mask": mask,
            "lane_1_open": bool(mask & 0x01),
            "lane_8_open": bool(mask & 0x80),
        })
    return rows


def compare_waves(left: Program, right: Program) -> dict:
    assert left.clock == right.clock
    by_lane = [0] * left.clock.lanes
    first = None
    changed = 0
    for tick, (a, b) in enumerate(zip(left.wave, right.wave)):
        delta = a ^ b
        if not delta:
            continue
        changed += 1
        if first is None:
            first = {"tick": tick, "v1_mask": a, "v2_mask": b}
        while delta:
            low = delta & -delta
            by_lane[low.bit_length() - 1] += 1
            delta ^= low
    return {"equal": changed == 0, "changed_ticks": changed,
            "first": first, "by_lane": by_lane}


# ---- 期望清单 ---------------------------------------------------------------
def build_manifest() -> dict:
    iv = interleave_wave()
    em = empty_wave()
    iv_v1, iv_v2 = encode(iv, 1), encode(iv, 2)
    em_v1, em_v2 = encode(em, 1), encode(em, 2)
    gold = {"interleave17-v1.gfs": iv_v1, "interleave17-v2.gfs": iv_v2,
            "empty-v1.gfs": em_v1, "empty-v2.gfs": em_v2}
    faults = build_faults(iv_v1, iv_v2, iv)

    iv_edges = [{"tick": t, "change_mask": m, "offset": HEADER_BYTES + i * EDGE_BYTES}
                for i, (t, m) in enumerate(edge_table(iv))]
    em_edges = []

    def packet_entry(name: str, raw: bytes, program: Program, edges: list) -> dict:
        version = raw[4]
        size = HEADER.unpack_from(raw)[6]
        return {
            "file": name,
            "version": version,
            "total_bytes": len(raw),
            "body_bytes": size,
            "sha256": sha256_hex(raw),
            "crc32_over_header_body": f"0x{crc32(raw[:HEADER_BYTES + size]):08x}",
            "crc_field_bytes": raw[-TRAILER_BYTES:].hex(),
            "clock": {"lanes": program.clock.lanes, "tick_us": program.clock.tick_us,
                      "ticks": program.clock.ticks},
            "wave_id": wave_identity(program),
            "edge_records": edges,
            "per_tick": per_tick_table(program),
        }

    manifest = {
        "schema": "gatefolia-offline-vectors-1",
        "tick_us": TICK_US,
        "golden": [
            packet_entry("interleave17-v1.gfs", iv_v1, iv, iv_edges),
            packet_entry("interleave17-v2.gfs", iv_v2, iv, iv_edges),
            packet_entry("empty-v1.gfs", em_v1, em, em_edges),
            packet_entry("empty-v2.gfs", em_v2, em, em_edges),
        ],
        "pair_check": compare_waves(decode(iv_v1), decode(iv_v2)),
        "empty_pair_check": compare_waves(decode(em_v1), decode(em_v2)),
        "faults": [
            {"file": name + ".gfs", "construction": item["why"],
             "expected_reject": item["expect"], "sha256": sha256_hex(item["raw"]),
             "total_bytes": len(item["raw"])}
            for name, item in sorted(faults.items())
        ],
        "receipt_isolation": receipt_isolation_check(
            list(gold.values()), [item["raw"] for item in faults.values()]),
    }
    return manifest


def canonical_json(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=True, sort_keys=True, indent=2).encode("ascii")


# ---- build / verify / print -------------------------------------------------
def do_build(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    manifest = build_manifest()
    iv = interleave_wave()
    em = empty_wave()
    iv_v1, iv_v2 = encode(iv, 1), encode(iv, 2)
    em_v1, em_v2 = encode(em, 1), encode(em, 2)
    files = {"interleave17-v1.gfs": iv_v1, "interleave17-v2.gfs": iv_v2,
             "empty-v1.gfs": em_v1, "empty-v2.gfs": em_v2}
    for name, raw in files.items():
        (out / name).write_bytes(raw)
    for name, item in sorted(build_faults(iv_v1, iv_v2, iv).items()):
        (out / (name + ".gfs")).write_bytes(item["raw"])

    # 偏移注释图
    marks_iv = header_marks(iv.clock, len(iv_v1) - HEADER_BYTES - TRAILER_BYTES)
    marks_iv2 = header_marks(iv.clock, len(iv_v2) - HEADER_BYTES - TRAILER_BYTES)
    marks_em = header_marks(em.clock, 0)
    marks_em2 = header_marks(em.clock, em.clock.plane_bytes * em.clock.lanes)
    notes = []
    notes.append("# interleave17-v1.gfs 偏移注释（V1 边沿表）\n" + annotate(iv_v1, marks_iv))
    notes.append("\n\n# interleave17-v2.gfs 偏移注释（V2 位平面，8 路各 3 字节）\n"
                 + annotate(iv_v2, marks_iv2))
    notes.append("\n\n# empty-v1.gfs 偏移注释（V1 空正文，零条边沿）\n"
                 + annotate(em_v1, marks_em))
    notes.append("\n\n# empty-v2.gfs 偏移注释（V2 全零位平面，8 路各 2 字节）\n"
                 + annotate(em_v2, marks_em2))
    (out / "hexdump-annotated.txt").write_text("\n".join(notes) + "\n", encoding="utf-8")

    (out / "expected.json").write_bytes(canonical_json(manifest) + b"\n")
    archive = out.parent / (out.name + ".tar.gz")
    with tarfile.open(archive, "w:gz") as tar:
        for path in sorted(out.iterdir()):
            info = tar.gettarinfo(path, arcname=f"{out.name}/{path.name}")
            info.mtime = 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            tar.addfile(info, path.open("rb"))
    print(f"built {out} and {archive}")


def do_verify(root: Path) -> int:
    manifest = json.loads((root / "expected.json").read_text(encoding="ascii"))
    failures = []

    def check(cond, label):
        if not cond:
            failures.append(label)

    rebuilt = build_manifest()
    check(canonical_json(rebuilt) + b"\n" == (root / "expected.json").read_bytes(),
          "expected.json 与重算结果不一致（确定性失败）")

    for entry in manifest["golden"]:
        raw = (root / entry["file"]).read_bytes()
        check(len(raw) == entry["total_bytes"], f"{entry['file']} 长度不符")
        check(sha256_hex(raw) == entry["sha256"], f"{entry['file']} sha256 不符")
        check(reject_of(raw) is None, f"{entry['file']} 本应通过却被拒收")
        program = decode(raw)
        check(wave_identity(program) == entry["wave_id"], f"{entry['file']} 语义摘要不符")
        check(per_tick_table(program) == entry["per_tick"], f"{entry['file']} 逐拍状态不符")

    check(manifest["pair_check"]["equal"] is True, "interleave17 同谱对逐拍不一致")
    check(manifest["empty_pair_check"]["equal"] is True, "empty 同谱对逐拍不一致")
    for entry in manifest["faults"]:
        raw = (root / entry["file"]).read_bytes()
        got = reject_of(raw)
        check(got == entry["expected_reject"],
              f"{entry['file']} 拒收不符: 得 {got} 期望 {entry['expected_reject']}")
        check(sha256_hex(raw) == entry["sha256"], f"{entry['file']} sha256 不符")

    iso = manifest["receipt_isolation"]
    check(iso["refused_left_no_record"] is True, "拒收件产生了交接记录")
    check(iso["rows_packets"] == 4 and iso["rows_receipts"] == 4, "通过件落库数量不符")

    if failures:
        for label in failures:
            print("FAIL", label, file=sys.stderr)
        return 1
    print("verify ok: 4 golden,", len(manifest["faults"]),
          "faults, pair ticks identical, no receipt on reject")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="光闸谱离线兼容样件工具")
    sub = parser.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="在空目录重建样件与清单")
    b.add_argument("out", type=Path)
    v = sub.add_parser("verify", help="复核目录内全部样件与清单")
    v.add_argument("root", type=Path)
    sub.add_parser("print", help="输出重算的 expected.json")
    args = parser.parse_args()
    if args.cmd == "build":
        do_build(args.out)
        return 0
    if args.cmd == "verify":
        return do_verify(args.root)
    sys.stdout.buffer.write(canonical_json(build_manifest()) + b"\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
