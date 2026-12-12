"""乱序交回页组的收件箱：逐页核对、冲突定位与整组复原。

收件箱不依赖发送方在场。每个合法页单独可读、可核对拍区间与开闸状态；
坏页、串组页和同位置异内容页都会指出具体位置，先前已收的合法页不受影响。
只有同一页组、拍区间恰好无缝覆盖全谱且无任何冲突时，整组才允许签收复原。
"""
from dataclasses import dataclass, field

from . import paging
from .faults import Rejected
from .geometry import Clock
from .program import Program


@dataclass(slots=True)
class Inbox:
    pages: dict = field(default_factory=dict)          # 序号 -> Page
    duplicates: int = 0                                # 完全相同的重发页数
    faults: list = field(default_factory=list)         # 坏页/同位置冲突等拒收记录
    foreign: list = field(default_factory=list)        # 串组页（标识不属于当前组）

    def feed(self, raw):
        """交回一页；坏页不抛出，登记后返回 None，合法页返回 Page。"""
        try:
            page = paging.parse_page(raw)
        except Rejected as exc:
            self.faults.append({"code": exc.code, "message": str(exc), "offset": exc.offset})
            return None
        prior = self.pages.get(page.index)
        if prior is not None:
            if prior.raw == page.raw:
                self.duplicates += 1
                return prior
            # 同序号位置交回异内容是最具体的冲突，优先于组标识判定。
            self.faults.append({
                "code": "page_conflict",
                "message": f"第 {page.index} 页同位置交回了不同内容",
                "index": page.index,
                "first_group": prior.group_id.hex(),
                "second_group": page.group_id.hex(),
            })
            return None
        anchor = next(iter(self.pages.values()), None)
        if anchor is not None and page.group_id != anchor.group_id:
            self.foreign.append({
                "index": page.index, "group_id": page.group_id.hex(),
                "expected": anchor.group_id.hex(),
                "code": "foreign_group", "message": "页组标识与已收页不一致，拒绝串组",
            })
            return None
        self.pages[page.index] = page
        return page

    def _anchor(self):
        if not self.pages:
            raise Rejected("pages_empty", "还没有任何合法页，无法核对页组")
        return next(iter(self.pages.values()))

    def status(self):
        """当前收件箱的可核对视图：合法页始终可查，缺口与冲突逐项列出。"""
        if not self.pages:
            reason = self.faults[0]["code"] if self.faults else "pages_empty"
            return {
                "assembled": False,
                "reason": reason,
                "held_pages": [],
                "missing": [],
                "gaps": [],
                "overlaps": [],
                "span_faults": [],
                "faults": list(self.faults),
                "foreign": list(self.foreign),
                "duplicates": self.duplicates,
            }
        anchor = self._anchor()
        indices = sorted(self.pages)
        missing = [i for i in range(anchor.page_count) if i not in self.pages]
        gaps, overlaps, span_faults = _coverage(anchor, [self.pages[i] for i in indices])
        held = [self.pages[i].view() for i in indices]
        assembled = not (missing or gaps or overlaps or span_faults or self.faults or self.foreign)
        result = {
            "assembled": assembled,
            "group_id": anchor.group_id.hex(),
            "page_count": anchor.page_count,
            "received_count": len(self.pages),
            "missing": missing,
            "gaps": gaps,
            "overlaps": overlaps,
            "span_faults": span_faults,
            "faults": list(self.faults),
            "foreign": list(self.foreign),
            "duplicates": self.duplicates,
            "held_pages": held,
        }
        if not assembled:
            result["reason"] = _reason(result)
        return result

    def assemble(self) -> Program:
        """完整核对后复原原谱；任一缺口、冲突或串组都明确拒收，整组不可签收。"""
        anchor = self._anchor()
        state = self.status()
        if not state["assembled"]:
            detail = {key: state[key] for key in
                      ("missing", "gaps", "overlaps", "span_faults", "faults", "foreign")
                      if state[key]}
            raise Rejected(state["reason"], "页组未通过完整核对，不能复原签收",
                           status=422, detail=detail)
        indices = sorted(self.pages)
        wave = bytearray()
        for index in indices:
            page = self.pages[index]
            if (page.clock != anchor.clock or page.group_id != anchor.group_id
                    or page.page_count != anchor.page_count):
                raise Rejected("page_conflict", f"第 {index} 页与页组声明冲突", status=422)
            wave.extend(page.wave)
        program = Program(Clock(anchor.clock.lanes, anchor.clock.tick_us, anchor.clock.ticks), bytes(wave))
        if paging.group_identity(program) != anchor.group_id:
            raise Rejected("group_identity", "复原谱与页组标识不一致", status=422)
        return program


def _coverage(anchor, ordered):
    """检查已收页的拍区间是否无缝覆盖 [0, ticks)，返回缺口、重叠与区间违规。"""
    gaps, overlaps, span_faults = [], [], []
    width = paging.PAYLOAD_BYTES
    cursor = 0
    for position, page in enumerate(ordered):
        if page.clock != anchor.clock or page.page_count != anchor.page_count:
            span_faults.append({"index": page.index, "code": "page_header_conflict",
                                "message": "页头几何或页数与页组不一致"})
        # 标准切分下，序号与拍区间是确定性绑定，被篡改的区间单独报违规。
        expect_start = page.index * width
        expect_end = min(anchor.clock.ticks, expect_start + width)
        if (page.start, page.end) != (expect_start, expect_end):
            span_faults.append({"index": page.index, "code": "page_span_conflict",
                                "message": "页拍区间与其序号不匹配",
                                "between": [page.start, page.end]})
        if page.index != position:
            # 序号不从零连续（中间缺页或越序占位），按缺口报告。
            gaps.append({"after": position - 1, "between": [cursor, page.start]})
        elif page.start != cursor:
            bucket = overlaps if page.start < cursor else gaps
            bucket.append({"after": page.index - 1, "between": [cursor, page.start]})
        cursor = max(cursor, page.end)
    if cursor != anchor.clock.ticks:
        span_faults.append({"code": "span_uncovered",
                            "message": "已收页拍区间未恰好覆盖全谱",
                            "between": [cursor, anchor.clock.ticks]})
    return gaps, overlaps, span_faults


def _reason(state):
    # 坏页、同位置异内容等结构冲突最具体，优先于串组、缺页与区间缺口。
    if state["faults"]:
        return state["faults"][0]["code"]
    if state["foreign"]:
        return "foreign_group"
    if state["missing"]:
        return "page_missing"
    if state["gaps"] or state["overlaps"] or state["span_faults"]:
        return "span_gap"
    if not state["held_pages"]:
        return "pages_empty"
    return "page_group_incomplete"
