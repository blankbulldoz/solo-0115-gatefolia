from dataclasses import dataclass

from . import edges, envelope, planes
from .faults import Rejected
from .identity import packet_identity, wave_identity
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


def decode(raw: bytes) -> Intake:
    framed = envelope.read(raw)
    reader = edges if framed.version == 1 else planes
    program = Program(framed.clock, reader.decode(framed.clock, framed.body, len(raw)))
    return Intake(framed.version, len(framed.body), program, packet_identity(raw), wave_identity(program))


def encode(program: Program, version: int) -> bytes:
    if type(version) is not int or version not in (1, 2):
        raise Rejected("version", "目标格式只支持第一代或第二代")
    body = edges.encode(program.wave) if version == 1 else planes.encode(program.clock, program.wave)
    return envelope.write(version, program.clock, body)
