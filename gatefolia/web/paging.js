import { asBlob, download, get, post } from "./client.js";
import { find, handle, note } from "./display.js";

function describe(state) {
  if (state.assembled) {
    return `页组复原通过 · ${state.page_count} 页 · 重发 ${state.duplicates} 页 · 时序摘要 ${state.wave_id.slice(0, 12)} · ${state.restored_ticks} 拍`;
  }
  const parts = [];
  if (state.missing?.length) parts.push(`缺页 ${state.missing.join("、")}`);
  if (state.gaps?.length) parts.push(`拍区间缺口 ${state.gaps.map(g => `[${g.between[0]},${g.between[1]})`).join("、")}`);
  if (state.overlaps?.length) parts.push(`拍区间重叠 ${state.overlaps.length} 处`);
  if (state.span_faults?.length) parts.push(state.span_faults.map(f => f.message).join("；"));
  if (state.faults?.length) parts.push(state.faults.map(f => `${f.message}${Number.isInteger(f.offset) ? `（字节 ${f.offset}）` : ""}`).join("；"));
  if (state.foreign?.length) parts.push(state.foreign.map(f => f.message).join("；"));
  return `整组不可签收：${parts.join("；") || state.reason || "未通过核对"}`;
}

// 取两份分页演示谱的页组，并把每页作为独立文件下载，模拟离线逐页交接。
handle("page-sample-form", "page-sample-result", async data => {
  const doc = await get(`pages/${data.get("name")}`);
  doc.pages.forEach((packet, index) => {
    const padded = String(index).padStart(String(doc.page_count).length, "0");
    download(asBlob(packet), `gatefolia-${data.get("name")}-page-${padded}.gfpg`);
  });
  note("page-sample-result", `页组 ${doc.group_id.slice(0, 12)} · ${doc.page_count} 页 · 每页 ${doc.page_bytes} 字节，已逐页下载`);
});

// 把当前已查验谱导出为页组，逐页下载。
handle("page-export-form", "page-export-result", async data => {
  const packet = window.__gatefoliaCurrent?.packet;
  if (!packet) throw new Error("请先在上方打开一份通过查验的谱件");
  const doc = await post("page-export", { packet });
  doc.pages.forEach((frame, index) => {
    const padded = String(index).padStart(String(doc.page_count).length, "0");
    download(asBlob(frame), `gatefolia-export-page-${padded}.gfpg`);
  });
  note("page-export-result", `已导出 ${doc.page_count} 页 · 页组 ${doc.group_id.slice(0, 12)} · 每页 ${doc.page_bytes} 字节`);
});

// 乱序交回多页（可多选、可重复选取重发页），由后端逐页核对并尝试复原。
handle("page-check-form", "page-check-result", async data => {
  const files = Array.from(data.get("files") || []);
  if (!files.length) throw new Error("请选择至少一个页文件");
  const pages = [];
  for (const file of files) {
    if (file.size !== 1024) throw new Error(`${file.name} 不是 1024 字节定长页`);
    const bytes = new Uint8Array(await file.arrayBuffer());
    let binary = "";
    for (let base = 0; base < bytes.length; base += 8192) binary += String.fromCharCode(...bytes.subarray(base, base + 8192));
    pages.push(btoa(binary));
  }
  let result;
  try {
    result = await post("page-check", { pages });
  } catch (error) {
    note("page-check-result", error.message, true);
    return;
  }
  const held = result.held_pages || [];
  note("page-check-result", `${describe(result)}。已收合法页 ${held.length} 页，逐页拍区间与开闸状态仍可单独核对。`, !result.assembled);
  renderHeld(held);
});

function renderHeld(held) {
  const list = find("page-held");
  list.replaceChildren();
  for (const page of held) {
    const item = document.createElement("li");
    item.textContent = `第 ${page.index}/${page.page_count} 页 · 拍 [${page.start}, ${page.end}) · 开闸 ${page.open_ticks} 拍 · 组 ${page.group_id.slice(0, 12)}`;
    list.append(item);
  }
}
