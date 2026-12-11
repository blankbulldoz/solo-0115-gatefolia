from dataclasses import dataclass

from .faults import Rejected
from .geometry import Clock


@dataclass(frozen=True, slots=True)
class Program:
    clock: Clock
    wave: bytes

    def __post_init__(self):
        if len(self.wave) != self.clock.ticks or any(level & ~self.clock.active_bits for level in self.wave):
            raise Rejected("wave_shape", "每拍闸位不符合时序几何")
