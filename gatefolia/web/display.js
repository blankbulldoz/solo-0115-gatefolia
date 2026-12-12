export const find = id => document.getElementById(id);
export const representation = version => version === 1 ? "边沿表" : "位平面";

export function note(id, message, error = false) {
  const element = find(id);
  element.textContent = message;
  element.toggleAttribute("data-error", error);
}

const spanText = span => span === null ? "无记录可引（起始全闭）" : `原始字节 ${span[0]}–${span[1]}`;

export function evidenceLines(evidence) {
  if (!evidence) return [];
  const lines = [
    `外层长度与 CRC 已通过，以下仅为内层局部实据`,
    evidence.verified_ticks_until === null
      ? "存在整路待查，原件没有整体已核终点"
      : `可核对至第 ${evidence.verified_ticks_until} 拍前，第 ${evidence.unknown_from_tick} 拍起未知`,
    `实据字节范围 ${evidence.evidence_byte_span[0]}–${evidence.evidence_byte_span[1]}`,
  ];
  for (const lane of evidence.lanes) {
    if (lane.status === "unknown_lane") {
      lines.push(`闸 ${lane.lane}：整路待查，不给出任何区间`);
      continue;
    }
    lines.push(`闸 ${lane.lane}：可核对拍 [0, ${lane.verified_ticks[1]})，第 ${lane.unknown_from_tick} 拍起未知`);
    for (const item of lane.intervals) {
      lines.push(`  拍 [${item.tick_start}, ${item.tick_end}) · ${item.open ? "开" : "闭"} · ${spanText(item.byte_span)}`);
    }
    if (lane.more_available) {
      lines.push(`  另有 ${lane.interval_total - lane.interval_returned} 个区间可查（每路上限 ${evidence.interval_limit} 个）`);
    }
  }
  return lines;
}

export function handle(id, output, runAction) {
  find(id).addEventListener("submit", async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const buttons = Array.from(form.querySelectorAll("button"));
    if (buttons.some(button => button.disabled)) return;
    buttons.forEach(button => { button.disabled = true; });
    note(output, "处理中…");
    try {
      await runAction(new FormData(form), event.submitter);
    } catch (error) {
      note(output, error instanceof Error ? error.message : "操作未完成", true);
    } finally {
      buttons.forEach(button => { button.disabled = false; });
    }
  });
}
