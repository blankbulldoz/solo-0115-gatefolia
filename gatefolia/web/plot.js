import { find } from "./display.js";

const canvas = find("plot");
let view;

function draw() {
  const width = canvas.clientWidth;
  const height = canvas.clientHeight;
  const density = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * density);
  canvas.height = Math.round(height * density);
  const context = canvas.getContext("2d");
  context.scale(density, density);
  if (!view) return;
  const left = 68;
  const right = width - 18;
  const bottom = height - 28;
  const scale = (right - left) / (view.end - view.start);
  const locate = tick => left + (tick - view.start) * scale;
  context.font = "12px ui-monospace, monospace";
  context.fillStyle = "#c3d2d0";
  const divisions = Math.min(view.end - view.start, width < 450 ? 5 : 10);
  for (let index = 0; index <= divisions; index++) {
    const tick = view.start + Math.round(index * (view.end - view.start) / divisions);
    const x = locate(tick);
    context.strokeStyle = "#29434a";
    context.beginPath();
    context.moveTo(x, 10);
    context.lineTo(x, bottom);
    context.stroke();
    context.textAlign = index === divisions ? "right" : "center";
    context.fillText(String(tick), x, height - 9);
  }
  const rowHeight = (bottom - 18) / view.rows.length;
  for (const { lane, spans } of view.rows) {
    const line = 17 + (lane + 1) * rowHeight - 7;
    context.fillStyle = "#c3d2d0";
    context.textAlign = "left";
    context.fillText(`闸 ${lane}`, 15, line + 3);
    context.strokeStyle = "#486269";
    context.beginPath();
    context.moveTo(left, line);
    context.lineTo(right, line);
    context.stroke();
    context.fillStyle = "#b7df78";
    for (const [start, end] of spans) context.fillRect(locate(start), line - 10, locate(end) - locate(start), 10);
  }
}

export function renderWindow(next) {
  view = next;
  draw();
  const list = find("interval-summary");
  list.replaceChildren();
  for (const row of next.rows) {
    const item = document.createElement("li");
    const ranges = row.spans.slice(0, 40).map(([lo, hi]) => `[${lo}, ${hi})`).join("、");
    const tail = row.spans.length > 40 ? `　共 ${row.spans.length} 段，可缩小窗口继续查阅` : "";
    item.textContent = `闸 ${row.lane} 开启 ${row.open_ticks} 拍　${ranges || "全闭"}${tail}`;
    list.append(item);
  }
}

new ResizeObserver(draw).observe(canvas);
