from dataclasses import dataclass
from zlib import crc32

from . import edges, envelope, planes
from .faults import Rejected
from .identity import packet_hasher, wave_identity
from .limits import HEADER_BYTES, MAX_PACKET
from .program import Program


@dataclass(frozen=True, slots=True)
class Intake:
    version: int
    body_bytes: int
    program: Program
    packet_id: str
    wave_id: str

    def view(self):
        return {"version": self.version, "body_bytes": self.body_bytes, "packet_id": self.packet_id,
                "wave_id": self.wave_id, **self.program.clock.view()}


class Receiver:
    """分段收件契约：连续交入字节片段，整件收齐后 finish 交付 Intake。

    与整件读取共用同一边界：先规模与固定头声明，再长度、校验和，最后内层结构；
    拒收的故障类别与绝对偏移不随切片方式改变。一次收件失败或交付后即关闭，
    另开实例即可接收下一件，互不影响。
    """

    def __init__(self):
        self._received = 0
        self._header = bytearray()
        self._head = None
        self._header_fault = None
        self._reader = None
        self._crc = 0
        self._trailer = bytearray()
        self._identity = packet_hasher()
        self._fault = None
        self._intake = None

    @property
    def held_bytes(self):
        """常驻工作缓冲：头部残余、校验字段与内层暂存的载荷片段，不含调用方当前片段与最终成品。"""
        held = len(self._header) + len(self._trailer)
        if self._reader is not None:
            held += self._reader.held_bytes
        return held

    def feed(self, fragment):
        if self._fault is not None:
            raise self._fault
        if self._intake is not None:
            raise Rejected("receiver_closed", "本次收件已结束，请另开输入")
        view = memoryview(fragment)
        self._identity.update(view)
        self._received += len(view)
        if self._received > MAX_PACKET:
            self._fault = Rejected("packet_limit", "谱件超过最大字节数", offset=MAX_PACKET)
            raise self._fault
        at = self._received - len(view)
        if at < HEADER_BYTES:
            take = min(len(view), HEADER_BYTES - at)
            self._crc = crc32(view[:take], self._crc)
            self._header += view[:take]
            if len(self._header) == HEADER_BYTES:
                self._open()
            view = view[take:]
            at += take
        head = self._head
        if head is not None and len(view):
            if at < head.crc_at:
                take = min(len(view), head.crc_at - at)
                self._crc = crc32(view[:take], self._crc)
                self._reader.accept(view[:take])
                view = view[take:]
                at += take
            if at < head.total:
                take = min(len(view), head.total - at)
                self._trailer += view[:take]
                view = view[take:]
                at += take
        # 声明之外的尾接字节只计入总数，由 finish 统一拒收。

    def _open(self):
        try:
            self._head = envelope.heading(self._header)
        except Rejected as exc:
            self._header_fault = exc
        else:
            reader = edges.Reader if self._head.version == 1 else planes.Reader
            self._reader = reader(self._head.clock, self._head.size)
        self._header.clear()

    def finish(self) -> Intake:
        if self._fault is not None:
            raise self._fault
        if self._intake is not None:
            raise Rejected("receiver_closed", "本次收件已结束，请另开输入")
        try:
            self._intake = self._settle()
        except Rejected as exc:
            self._fault = exc
            raise
        return self._intake

    def _settle(self) -> Intake:
        if self._received < HEADER_BYTES:
            raise Rejected("short_header", "谱件头部未收完整", offset=self._received)
        if self._header_fault is not None:
            raise self._header_fault
        head = self._head
        if self._received != head.total:
            code = "truncated" if self._received < head.total else "trailing"
            raise Rejected(code, "实际字节数与声明不符", offset=min(self._received, head.total))
        if self._crc != envelope.CRC.unpack(bytes(self._trailer))[0]:
            raise Rejected("checksum", "包络校验不符", offset=head.crc_at)
        if self._reader.error is not None:
            raise self._reader.error
        wave = self._reader.close()
        program = Program(head.clock, wave)
        return Intake(head.version, head.size, program, self._identity.hexdigest(), wave_identity(program))


def decode(raw: bytes) -> Intake:
    receiver = Receiver()
    receiver.feed(raw)
    return receiver.finish()


def encode(program: Program, version: int) -> bytes:
    if type(version) is not int or version not in (1, 2):
        raise Rejected("version", "目标格式只支持第一代或第二代")
    body = edges.encode(program.wave) if version == 1 else planes.encode(program.clock, program.wave)
    return envelope.write(version, program.clock, body)
