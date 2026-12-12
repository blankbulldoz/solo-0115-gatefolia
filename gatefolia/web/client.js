export const base = "/gatefolia/v1/";

async function checked(response) {
  if (response.ok) return response;
  const data = await response.json().catch(() => ({}));
  const error = data.error;
  if (!error) throw new Error("请求未完成，请稍后重试");
  const position = Number.isInteger(error.offset) ? `（字节 ${error.offset}）` : "";
  const failure = new Error(`${error.message}${position}`);
  failure.evidence = error.evidence ?? null;
  throw failure;
}

export async function get(route) {
  return checked(await fetch(base + route));
}

export async function post(route, data) {
  const response = await fetch(base + route, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
  return (await checked(response)).json();
}

export async function toPacket(blob) {
  if (!blob || blob.size > 327704) throw new Error("请选取不超过 327,704 字节的谱件");
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let result = "";
  for (let base = 0; base < bytes.length; base += 8192) result += String.fromCharCode(...bytes.subarray(base, base + 8192));
  return btoa(result);
}

export function asBlob(packet) {
  const bytes = Uint8Array.from(atob(packet), character => character.charCodeAt(0));
  return new Blob([bytes], { type: "application/octet-stream" });
}

export function download(blob, name) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = name;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
