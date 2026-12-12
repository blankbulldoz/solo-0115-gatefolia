import { post } from "./client.js";
import { find, handle, note } from "./display.js";

const lanes = () => find("readback-map").getContext("2d");
let state = null;
let planPacket = "";
let readbackId = "";
let runs = 0;

function bytes(value) {
  const binary = atob(value);
  const out = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index++) out[index] = binary.charCodeAt(index);
  return out;
}

function bit(plane, tick) {
  return (plane[tick >> 3] >> (tick & 7)) & 1;
}

const shade = ["#c9c3b6", "#8bbf6a", "#e0a44a", "#c4553f"];

function draw() {
  const canvas = find("readback-map");
  const width = canvas.clientWidth || 600;
  const height = canvas.clientHeight || 220;
  const density = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * density);
  canvas.height = Math.round(height * density);
  const context = lanes();
  context.setTransform(density, 0, 0, density, 0, 0);
  context.clearRect(0, 0, width, height);
  if (!state) return;
  const gutter = 64;
  const plot = width - gutter - 8;
  const { ticks, planes } = state;
  const rows = planes.agree.length;
  const rowHeight = (height - 26) / rows;
  const columns = Array.from({ length: rows }, () => new Uint8Array(plot));
  for (let lane = 0; lane < rows; lane++) {
    const agree = bytes(planes.agree[lane]);
    const deviation = bytes(planes.deviation[lane]);
    const conflict = bytes(planes.conflict[lane]);
    for (let tick = 0; tick < ticks; tick++) {
      const column = Math.min(plot - 1, Math.floor((tick * plot) / ticks));
      const value = bit(conflict, tick) ? 3 : bit(deviation, tick) ? 2 : bit(agree, tick) ? 1 : 0;
      if (value > columns[lane][column]) columns[lane][column] = value;
    }
  }
  context.font = "12px ui-monospace, monospace";
  context.textAlign = "left";
  for (let lane = 0; lane < rows; lane++) {
    const top = 8 + lane * rowHeight;
    context.fillStyle = "#c3d2d0";
    context.fillText(`闸 ${lane}`, 8, top + rowHeight / 2 + 4);
    for (let column = 0; column < plot; column++) {
      context.fillStyle = shade[columns[lane][column]];
      context.fillRect(gutter + column, top, 1, Math.max(2, rowHeight - 3));
    }
  }
  context.fillStyle = "#c3d2d0";
  const divisions = width < 450 ? 4 : 8;
  for (let index = 0; index <= divisions; index++) {
    const tick = Math.round((index * (ticks - 1)) / divisions);
    const x = gutter + (index * plot) / divisions;
    context.textAlign = index === divisions ? "right" : index === 0 ? "left" : "center";
    context.fillText(String(tick), x, height - 6);
  }
}

function fragment(where) {
  if (!where) return "谱外";
  return `${where.reading}·${where.segment} 第 ${where.tick} 拍（段内偏移 ${where.offset}）`;
}

function describe(view) {
  const list = find("readback-rows");
  list.replaceChildren();
  for (const row of view.lanes_detail) {
    const item = document.createElement("li");
    const parts = [`闸 ${row.lane}：吻合 ${row.agreed}`, `偏离 ${row.deviation}`, `待核 ${row.pending}`, `相反 ${row.conflict}`];
    if (row.first_difference) {
      const spot = row.first_difference;
      const seen = spot.observations.map(entry => `${entry.reading}=${entry.value}`).join("／");
      parts.push(`首差第 ${spot.tick} 拍（计划 ${spot.plan}，实测 ${seen}；${fragment(spot.observations[0])}）`);
    }
    if (row.first_conflict) {
      const spot = row.first_conflict;
      const seen = spot.observations.map(entry => `${entry.reading}（${entry.source}，${entry.polarity} 极性，原值 ${entry.raw}→${entry.value}）`).join("／");
      parts.push(`首处相反第 ${spot.tick} 拍：${seen}`);
    }
    if (row.first_pending) {
      const spot = row.first_pending;
      const gap = spot.range[1] - spot.range[0];
      parts.push(`首缺第 ${spot.tick} 拍起 ${gap} 格待核；前一片段 ${fragment(spot.before)}，后一片段 ${fragment(spot.after)}`);
    }
    item.textContent = parts.join("　");
    list.append(item);
  }
}

function render(view) {
  state = view;
  draw();
  const signoff = view.signoff;
  const labels = { coverage_incomplete: "仍有待核格", conflict: "仍有相反观测", deviation: "存在确定偏离" };
  const summary = `第 ${view.revision} 版 · 观测 ${signoff.observed}／${signoff.totals.cells} 格 · 吻合 ${signoff.totals.agreed} · 偏离 ${signoff.totals.deviation} · 相反 ${signoff.totals.conflict} · 待核 ${signoff.totals.pending}`;
  const verdict = signoff.eligible ? "覆盖完整且全部对上计划，可继续签收" : signoff.reasons.map(name => labels[name] || name).join("；");
  note("readback-result", `${summary} · ${verdict} · 首差证据已就位，本机 ${view.elapsed_ms ?? "—"} 毫秒`, !signoff.eligible);
  const replaced = view.replaced?.length ? ` · 已替换读数 ${view.replaced.join("／")}` : "";
  note("readback-sources", `来源 ${view.readings.map(item => `${item.reading}（${item.source}）`).join("／")}${replaced}`);
  describe(view);
}

async function sheet(name) {
  const response = await fetch(`/gatefolia/v1/readback-sample/${name}`);
  if (!response.ok) throw new Error("回读单无法读取");
  const data = await response.json();
  planPacket = data.packet;
  return data.segments;
}

handle("readback-form", "readback-result", async data => {
  const name = data.get("sheet");
  const segments = await sheet(name);
  readbackId = `desk-${++runs}`;
  state = null;
  note("readback-sources", "正在接入分段回读…");
  const view = await post("readback", { packet: planPacket, readback: readbackId, segments });
  render(view);
});

handle("readback-supplement-form", "readback-result", async data => {
  if (!state) throw new Error("请先打开一张回读单");
  const segments = await sheet(data.get("supplement"));
  const view = await post("readback", { packet: planPacket, readback: readbackId,
                                        revision: state?.revision ?? 1, segments });
  render(view);
});

handle("readback-replay-form", "readback-result", async data => {
  if (!state) throw new Error("请先打开一张回读单");
  const response = await post("readback-replay", { packet: planPacket, readback: readbackId,
                                                   revision: Number(data.get("revision")) });
  const verdict = response.matched ? "与原片段重走一致" : "无法复算";
  note("readback-result", `第 ${response.revision} 版（依据第 ${response.parent} 版）· ${verdict} · 证据 ${response.evidence.slice(0, 16)}`, !response.matched);
});

handle("readback-signoff-form", "readback-result", async data => {
  const view = state;
  if (!view) throw new Error("请先提交一次回读");
  const result = await post("readback-signoff", { packet: planPacket, readback: readbackId,
                                                  revision: view.revision,
                                                  parallel: Number(data.get("parallel")),
                                                  dark: Number(data.get("dark")) });
  note("readback-result", `已签收 · 收条 ${result.receipt.receipt_id.slice(0, 12)} · 依据第 ${result.revision} 版回读`);
});

new ResizeObserver(draw).observe(find("readback-map"));
