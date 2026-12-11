from dataclasses import dataclass

from .faults import Rejected
from .limits import MAX_LANES, MAX_TICKS, MAX_TICK_US


@dataclass(frozen=True, slots=True)
class Clock:
    lanes: int
    tick_us: int
    ticks: int

    def __post_init__(self):
        for value, limit, label, offset in (
            (self.lanes, MAX_LANES, "闸位数", 5),
            (self.tick_us, MAX_TICK_US, "单拍时长", 8),
            (self.ticks, MAX_TICKS, "总拍数", 12),
        ):
            if type(value) is not int or not 1 <= value <= limit:
                raise Rejected("clock_bounds", f"{label}超出允许范围", offset=offset)

    @property
    def active_bits(self):
        return (1 << self.lanes) - 1

    @property
    def plane_bytes(self):
        return (self.ticks + 7) // 8

    def view(self):
        return {"lanes": self.lanes, "tick_us": self.tick_us, "ticks": self.ticks}
