import { asBlob, download, get, post, toPacket } from "./client.js";
import { find, handle, note, representation } from "./display.js";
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
    if (order === nextSelection) note("intake-result", `${error.message}${current ? "。当前时轴保留上一份通过件。" : ""}`, true);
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
function offsetList(text, lanes) {
  const trimmed = text.trim();
  if (!trimmed) return null;
  const values = trimmed.split(",").map(item => Number(item.trim()));
  if (values.length !== lanes) throw new Error(`偏移须按 ${lanes} 路逐路给出，可用逗号分隔 -1、0、1`);
  return values;
}

function verdictLine(result) {
  const { label, counts, reference, coverage, extensions } = result;
  const referenceText = reference.first
    ? `准时谱第 ${reference.first.tick} 拍${reference.first.rule === "parallel" ? "超出并开限值" : `闸 ${reference.first.lane} 暗隔不足`}`
    : `准时谱通过 · 峰值 ${reference.peak_parallel} 路 · 最短暗隔 ${reference.minimum_dark === null ? "无复开" : `${reference.minimum_dark} 拍`}`;
  const parts = [`${label} · ${referenceText}`, `${counts.passing} 个组合通过／${counts.violating} 个违规`];
  if (coverage.first_violation_ticks) parts.push(`首违规拍位覆盖 ${coverage.first_violation_ticks[0]}–${coverage.first_violation_ticks[1]}`);
  if (extensions.length) parts.push(`${extensions.length} 段开启延伸出谱`);
  return parts.join(" · ");
}

function phaseTable(result) {
  const body = find("phase-detail");
  body.replaceChildren();
  if (!result.witnesses?.length && !result.coverage.examples) { body.hidden = true; return; }
  const rows = (result.witnesses || []).map(item => [item.kind === "pass" ? "通过" : "违规", item]);
  if (result.coverage.examples) for (const item of result.coverage.examples) rows.push(["违规", item]);
  const table = document.createElement("table");
  table.innerHTML = "<thead><tr><th>例子</th><th>逐路偏移</th><th>实际首违规</th><th>复算</th></tr></thead>";
  const tbody = table.createTBody();
  for (const [kind, item] of rows) {
    const row = tbody.insertRow();
    row.insertCell().textContent = kind;
    row.insertCell().textContent = `[${item.offsets.join(", ")}]`;
    const first = item.first;
    const detail = first
      ? (first.rule === "parallel"
          ? `第 ${first.tick} 拍 · 并开 ${first.observed ?? first.lanes?.length ?? "?"} 路`
          : `第 ${first.tick} 拍 · 闸 ${first.lane} 暗隔 ${first.observed ?? ""}`)
      : "无违规";
    row.insertCell().textContent = detail;
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "复放";
    button.addEventListener("click", () => {
      find("rule-form").elements.offsets.value = item.offsets.join(",");
    });
    row.insertCell().append(button);
  }
  body.append(table);
  body.hidden = false;
}

handle("rule-form", "policy-result", async (data, submitter) => {
  const reference = selected();
  const action = submitter?.value || "qualification";
  const offsets = offsetList(data.get("offsets"), reference.summary.lanes);
  const entry = { packet: reference.packet, parallel: Number(data.get("parallel")), dark: Number(data.get("dark")),
                  ...(offsets ? { offsets } : {}) };
  const result = await post(action, entry);
  if (action === "publish") {
    if (reference === current) note("policy-result", `已签收 · ${result.receipt_id.slice(0, 12)}`);
    await refresh(find("register-form").elements.wave_id.value.trim()).catch(error => note("register-result", error.message, true));
  } else if (reference === current) {
    const judged = result.qualification;
    if (result.mode === "replay") {
      const first = judged.first;
      note("policy-result", `复放偏移 [${judged.offsets.join(", ")}] · ${judged.passed ? "通过" : `第 ${first.tick} 拍${first.rule === "parallel" ? "超出并开限值" : `闸 ${first.lane} 暗隔不足`}`} · 峰值 ${judged.peak_parallel} 路`);
      find("phase-detail").hidden = true;
    } else {
      note("policy-result", verdictLine(judged), judged.verdict !== "signable");
      phaseTable(judged);
    }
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
