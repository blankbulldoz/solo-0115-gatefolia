"""把整谱拆成 1024 字节一页的离线页组，并在乱序交回时重组核对。

页是完全自描述的：合法页单独到手即可读出所属页组、拍区间与开闸状态，
不需要先持有整谱。页帧定长 1024 字节，小端字段，结构如下::

    偏移  长度  字段
    0     4     魔数 ``GFPG``
    4     1     版本（当前 1）
    5     1     闸位数 1..8
    6     2     保留字，必须为零
    8     4     单拍微秒
    12    4     全谱总拍数
    16    4     页组总页数
    20    4     本页序号，从 0 起
    24    4     本页起始拍（含）
    28    4     本页结束拍（不含）
    32    2     本页净荷长度
    34    2     保留字，必须为零
    36    16    页组标识：全谱几何与逐拍闸位的绑定摘要
    52    4     净荷 CRC-32（覆盖 52 之后的净荷字节）
    56    960   净荷（按实际长度填充，补位字节为零）
    1016  4     全帧 CRC-32（覆盖前 1016 字节）
    1020  4     保留尾字，必须为零

净荷是本页拍区间的逐拍闸位掩码，每拍一个字节，页边界只做字节切片，
不为切分插入任何边沿，因此跨页的长开闸不会在边界上多出一次开闸。
末页若不满 960 拍，净荷之后的补位字节必须为零。
"""
from dataclasses import dataclass
from hashlib import sha256
from struct import Struct
from zlib import crc32

from .faults import Rejected
from .geometry import Clock
from .program import Program

PAGE_BYTES = 1024
MAGIC = b"GFPG"
VERSION = 1
HEADER_BYTES = 56
PAYLOAD_BYTES = PAGE_BYTES - HEADER_BYTES - 8  # 960 拍净荷
FRAME_CRC_AT = PAGE_BYTES - 8
TAIL_BYTES = 4
MAX_PAGES = 1 << 16

# 定长头部（偏移 0..35，含 34..35 保留半字）、组标识与净荷校验（36..55）分开打包，
# 中间留出 16 字节组标识。
HEAD = Struct("<4sBBHIIIIIIHH")
META = Struct("<16sI")
FRAME_CRC = Struct("<I")
TAIL = Struct("<I")


@dataclass(frozen=True, slots=True)
class Page:
    """已核对的合法页。"""

    raw: bytes
    version: int
    clock: Clock
    page_count: int
    index: int
    start: int
    end: int
    group_id: bytes
    payload_crc: int

    @property
    def wave(self):
        return self.raw[HEADER_BYTES:HEADER_BYTES + (self.end - self.start)]

    def view(self):
        return {
            "index": self.index,
            "page_count": self.page_count,
            "group_id": self.group_id.hex(),
            "lanes": self.clock.lanes,
            "tick_us": self.clock.tick_us,
            "ticks": self.clock.ticks,
            "start": self.start,
            "end": self.end,
            "open_ticks": sum(bool(mask) for mask in self.wave),
            "crc32": self.payload_crc,
        }


def group_identity(program: Program) -> bytes:
    """全谱几何与逐拍闸位的 16 字节绑定标识，同谱两代表示得到同一标识。"""
    clock = program.clock
    digest = sha256(b"gatefolia-pages-v1\0")
    digest.update(Struct("<BII").pack(clock.lanes, clock.tick_us, clock.ticks))
    digest.update(program.wave)
    return digest.digest()[:16]


def _frame(program, page_count, index, start, end):
    payload = bytes(program.wave[start:end])
    gid = group_identity(program)
    head = HEAD.pack(
        MAGIC, VERSION, program.clock.lanes, 0, program.clock.tick_us,
        program.clock.ticks, page_count, index, start, end, len(payload), 0,
    )
    meta = META.pack(gid, crc32(payload))
    body = bytearray(PAGE_BYTES)
    body[:HEAD.size] = head
    body[36:36 + META.size] = meta
    body[HEADER_BYTES:HEADER_BYTES + len(payload)] = payload
    body[FRAME_CRC_AT:FRAME_CRC_AT + 4] = FRAME_CRC.pack(crc32(bytes(body[:FRAME_CRC_AT])))
    # 末尾保留字保持初始化的零。
    return bytes(body)


def paginate(program: Program):
    """把谱按连续拍区间切成若干 1024 字节定长页，返回页字节列表。"""
    if not isinstance(program, Program):
        raise Rejected("program_required", "分页入口须是已查验的谱")
    ticks = program.clock.ticks
    page_count = (ticks + PAYLOAD_BYTES - 1) // PAYLOAD_BYTES
    if page_count > MAX_PAGES:
        raise Rejected("page_limit", "谱长超过页组容量")
    pages = []
    for index in range(page_count):
        start = index * PAYLOAD_BYTES
        end = min(ticks, start + PAYLOAD_BYTES)
        pages.append(_frame(program, page_count, index, start, end))
    return pages


def _bad(code, message, offset):
    raise Rejected(code, message, offset=offset)


def parse_page(raw) -> Page:
    """核对单页定长帧；任何固定头、声明或校验问题都带页内零基偏移拒收。"""
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise Rejected("page_bytes", "页须是字节串")
    raw = bytes(raw)
    length = len(raw)
    if length != PAGE_BYTES:
        _bad("page_length", f"每页固定 {PAGE_BYTES} 字节", min(length, PAGE_BYTES))
    magic, version, lanes, flags, tick_us, ticks, page_count, index, start, end, size, head_rsv = (
        HEAD.unpack_from(raw, 0)
    )
    if magic != MAGIC:
        _bad("page_magic", "页识别字错误", 0)
    if version != VERSION:
        _bad("page_version", "不支持的页帧版本", 4)
    if flags:
        _bad("page_reserved", "页头保留字应为零", 6)
    if head_rsv:
        _bad("page_reserved", "页头保留字应为零", 34)
    if TAIL.unpack_from(raw, PAGE_BYTES - TAIL_BYTES)[0]:
        _bad("page_reserved", "页尾保留字应为零", PAGE_BYTES - TAIL_BYTES)
    try:
        clock = Clock(lanes, tick_us, ticks)
    except Rejected as exc:
        _bad("page_clock", "页头时序几何越界", exc.offset)
    if page_count == 0 or page_count > MAX_PAGES:
        _bad("page_count", "页组页数声明越界", 16)
    if index >= page_count:
        _bad("page_index", "页序号超出页组页数", 20)
    if not 0 <= start < end <= ticks:
        _bad("page_span", "页拍区间须落在谱内且至少含一拍", 24)
    if size != end - start:
        _bad("page_payload_size", "净荷长度与拍区间不符", 32)
    if HEADER_BYTES + size > FRAME_CRC_AT:
        _bad("page_payload_size", "净荷超出页帧容量", 32)
    gid, payload_crc = META.unpack_from(raw, 36)
    payload = raw[HEADER_BYTES:HEADER_BYTES + size]
    if any(raw[HEADER_BYTES + size:FRAME_CRC_AT]):
        _bad("page_padding", "净荷补位字节应为零", HEADER_BYTES + size)
    if crc32(payload) != payload_crc:
        _bad("page_payload_checksum", "页净荷校验不符", 52)
    if crc32(raw[:FRAME_CRC_AT]) != FRAME_CRC.unpack_from(raw, FRAME_CRC_AT)[0]:
        _bad("page_checksum", "页帧校验不符", FRAME_CRC_AT)
    active = clock.active_bits
    for offset, mask in enumerate(payload):
        if mask & ~active:
            _bad("page_gate_mask", "页内出现未声明闸位", HEADER_BYTES + offset)
    return Page(raw, version, clock, page_count, index, start, end, gid, payload_crc)
