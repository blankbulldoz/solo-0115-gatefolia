import { base, download, get, post, toPacket } from "./client.js";
import { find, handle, note, representation } from "./display.js";

function link(text, href) {
  const anchor = document.createElement("a");
  anchor.textContent = text;
  anchor.href = href;
  return anchor;
}

export async function refresh(waveId = "") {
  const response = await get(`register?wave_id=${encodeURIComponent(waveId)}`);
  const { receipts } = await response.json();
  const body = find("register-rows");
  body.replaceChildren();
  for (const record of receipts) {
    const row = body.insertRow();
    const rec = link(record.receipt_id.slice(0, 12), `${base}receipt/${record.receipt_id}`);
    rec.title = record.receipt_id;
    rec.addEventListener("click", async event => {
      event.preventDefault();
      try {
        const response = await get(`receipt/${record.receipt_id}`);
        download(await response.blob(), `光闸收条-${record.receipt_id.slice(0, 12)}.json`);
      } catch (error) { note("register-result", error.message, true); }
    });
    row.insertCell().append(rec);
    row.insertCell().textContent = representation(record.version);
    const digest = row.insertCell();
    digest.textContent = record.wave_id.slice(0, 16);
    digest.title = record.wave_id;
    row.insertCell().textContent = `并开 ≤ ${record.policy.parallel} · 暗隔 ≥ ${record.policy.dark}`;
    row.insertCell().append(link("下载原件", `${base}original/${record.packet_id}`));
  }
  note("register-result", receipts.length ? `${receipts.length} 条收条` : "暂无符合条件的交接记录");
}

handle("register-form", "register-result", data => refresh(data.get("wave_id").trim()));
handle("verify-form", "verify-result", async data => {
  const receiptFile = data.get("receipt");
  if (receiptFile.size > 8192) throw new Error("收条文件超过 8,192 字节");
  let receipt;
  try { receipt = JSON.parse(await receiptFile.text()); }
  catch { throw new Error("收条文件无法读取"); }
  const result = await post("verify", { receipt, packet: await toPacket(data.get("file")) });
  note("verify-result", `收条复算通过 · ${result.receipt_id.slice(0, 16)}`);
});
