import { asBlob, download, post } from "./client.js";
import { find, handle, note } from "./display.js";

function parseTriggers(text) {
  const value = text.trim();
  if (!value) return [];
  return value.split(",").map(item => {
    const tick = Number(item.trim());
    if (!Number.isInteger(tick)) throw new Error("触发拍号须为逗号分隔的整数");
    return tick;
  });
}

function parseTolerances(text) {
  return text.split("\n").map(line => line.trim()).filter(Boolean).map(line => {
    const [tick, early_us, late_us] = line.split(",").map(part => Number(part.trim()));
    if (!Number.isInteger(tick) || !Number.isInteger(early_us) || !Number.isInteger(late_us)) {
      throw new Error("容差每行须为「源拍, 提前微秒, 迟到微秒」三个整数");
    }
    return { tick, early_us, late_us };
  });
}

function renderMoves(rows) {
  const body = find("handover-moves");
  body.replaceChildren();
  for (const move of rows) {
    const row = body.insertRow();
    row.insertCell().textContent = move.order;
    row.insertCell().textContent = move.source_time_us;
    row.insertCell().textContent = move.target_time_us;
    row.insertCell().textContent = move.delta_us;
    row.insertCell().textContent = move.trigger ? "触发（原样）" : (move.moved ? "容差移动" : "未动");
  }
  find("handover-moves-wrap").hidden = false;
}

handle("handover-form", "handover-result", async data => {
  const current = window.__gatefoliaCurrent;
  if (!current) throw new Error("请先在上方打开或导入一份通过查验的谱件");
  const result = await post("handover", {
    packet: current.packet,
    target_tick_us: Number(data.get("target_tick_us")),
    parallel: Number(data.get("parallel")),
    dark: Number(data.get("dark")),
    version: Number(data.get("version")),
    probe: data.get("probe"),
    triggers: parseTriggers(data.get("triggers")),
    tolerances: parseTolerances(data.get("tolerances")),
  });
  if (result.probe === "triggers") {
    find("handover-moves-wrap").hidden = true;
    note("handover-result", `触发边沿 ${result.triggers.length} 条，全部零位移：` +
      result.triggers.map(t => `#${t.order} ${t.time_us}μs→${t.target_time_us}μs`).join("；"));
    return;
  }
  renderMoves(result.moves);
  if (result.probe === "nearest") {
    const first = result.nearest_qualification.first;
    note("handover-result", first
      ? `最近拍取整越限：${first.rule === "dark" ? `闸 ${first.lane} 暗隔仅 ${first.observed} 拍` : "并开超限"}（仅对照，未发成品）`
      : "最近拍取整恰好合格", Boolean(first));
    return;
  }
  const moved = result.moves.filter(m => m.moved).length;
  note("handover-result", `换拍合格 · 成品 ${result.target_clock.ticks} 拍 × ${result.target_clock.tick_us} 微秒 · ${moved} 条边沿位移，时刻账见下表`);
  download(asBlob(result.packet), `换拍成品-${result.target_clock.tick_us}us-v${result.version}.gfs`);
});
