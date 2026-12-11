from dataclasses import dataclass

from .faults import Rejected
from .geometry import Clock


@dataclass(frozen=True, slots=True)
class Policy:
    parallel: int
    dark: int

    def validate(self, clock: Clock):
        if type(self.parallel) is not int or not 1 <= self.parallel <= clock.lanes:
            raise Rejected("parallel_limit", "允许同时开启数须落在闸位范围内")
        if type(self.dark) is not int or not 0 <= self.dark <= clock.ticks:
            raise Rejected("dark_limit", "最短暗隔须落在谱长内")

    def view(self):
        return {"parallel": self.parallel, "dark": self.dark}
