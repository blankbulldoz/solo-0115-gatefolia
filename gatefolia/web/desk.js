import { asBlob, download, get, post, toPacket } from "./client.js";
import { evidenceLines, find, handle, note, representation } from "./display.js";
import { renderWindow } from "./plot.js";
import { refresh } from "./register.js";

let current;
let nextSelection = 0;

function selected() {
  if (!current) throw new Error("请先打开一份通过查验的谱件");
  return current;
}

async function accept(load, name) {
  const order = ++nextSelection;
  try {
    const packet = await load();
    const summary = await post("intake", { packet });
    const end = Math.min(summary.ticks, 96);
    const scope = await post("scope", { packet, start: 0, end });
    if (order !== nextSelection) return;
    current = { packet, summary };
    find("current-name").textContent = name;
    find("clock-label").textContent = `${summary.lanes} 路 · ${summary.ticks} 拍 · 每拍 ${summary.tick_us} 微秒 · ${representation(summary.version)}`;
    find("window-form").elements.start.value = 0;
    find("window-form").elements.end.value = end;
    find("download-current").hidden = false;
    renderWindow(scope);
    note("intake-result", `查验通过 · ${summary.body_bytes} 字节正文 · 原件 ${summary.packet_id.slice(0, 12)}`);
    for (const id of ["scope-result", "policy-result", "compare-result", "convert-result"]) note(id, "");
  } catch (error) {
    if (order !== nextSelection) return;
    const suffix = current ? "。当前时轴保留上一份通过件。" : "";
    const detail = evidenceLines(error.evidence);
    note("intake-result", detail.length ? `${error.message}${suffix}\n${detail.join("\n")}` : `${error.message}${suffix}`, true);
  }
}

function loadSample(name, version, fault, label) {
  return accept(async () => toPacket(await (await get(`sample/${name}?version=${version}&fault=${fault}`)).blob()), label);
}

handle("sample-form", "intake-result", data => {
  const menu = find("sample-form").elements.name;
  return loadSample(data.get("name"), data.get("version"), data.get("fault"), menu.selectedOptions[0].textContent);
});
handle("intake-form", "intake-result", data => accept(() => toPacket(data.get("file")), data.get("file").name));
find("download-current").addEventListener("click", event => {
  event.preventDefault();
  const { packet, summary } = selected();
  download(asBlob(packet), `光闸谱-${summary.packet_id.slice(0, 12)}.gfs`);
});
find("download-current").href = "#scope";

handle("window-form", "scope-result", async data => {
  const reference = selected();
  const view = await post("scope", { packet: reference.packet, start: Number(data.get("start")), end: Number(data.get("end")) });
  if (reference !== current) return;
  renderWindow(view);
  note("scope-result", `显示第 ${view.start} 拍至第 ${view.end} 拍前`);
});
handle("rule-form", "policy-result", async (data, submitter) => {
  const reference = selected();
  const action = submitter?.value || "qualification";
  const result = await post(action, { packet: reference.packet, parallel: Number(data.get("parallel")), dark: Number(data.get("dark")) });
  if (action === "publish") {
    if (reference === current) note("policy-result", `已签收 · ${result.receipt_id.slice(0, 12)}`);
    await refresh(find("register-form").elements.wave_id.value.trim()).catch(error => note("register-result", error.message, true));
  } else if (reference === current) {
    const dark = result.minimum_dark === null ? "无复开" : `${result.minimum_dark} 拍`;
    const failure = result.first ? `第 ${result.first.tick} 拍${result.first.rule === "parallel" ? "超出并开限值" : `闸 ${result.first.lane} 暗隔不足`}` : "资格通过";
    note("policy-result", `${failure} · 峰值 ${result.peak_parallel} 路 · 最短暗隔 ${dark}`, !result.passed);
  }
});
handle("compare-form", "compare-result", async data => {
  const active = selected();
  const result = await post("compare", { packet: active.packet, reference: await toPacket(data.get("file")) });
  if (active !== current) return;
  const first = result.first ? `首差第 ${result.first.tick} 拍 · 异拍 ${result.changed_ticks} · 各闸 ${result.by_lane.join("／")}` : "逐拍一致";
  note("compare-result", first);
});
handle("convert-form", "convert-result", async data => {
  const active = selected();
  const result = await post("convert", { packet: active.packet, version: Number(data.get("version")) });
  if (active !== current) return;
  download(asBlob(result.packet), `光闸谱-${result.packet_id.slice(0, 12)}.gfs`);
  note("convert-result", `复读一致 · ${representation(result.version)} · ${result.body_bytes} 字节正文`);
});

loadSample("ladder", 1, "none", "梯脉样件");
refresh().catch(error => note("register-result", error.message, true));
