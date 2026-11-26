// Pure parts of the WhatsApp bot (no socket), so they can be tested.

export const STYLE = "Kamu sedang membalas lewat WhatsApp. Pakai format WhatsApp: *tebal*, _miring_, ```kode```. " +
  "Jangan pakai tabel atau heading markdown. Jawab ringkas, pecah jadi paragraf pendek.";
export const MAX_TURNS = 20;

const digits = (jid) => String(jid || "").split("@")[0].split(":")[0];

// WhatsApp may address a chat by LID (xxx@lid); remoteJidAlt then carries the phone-number JID.
export function isOwner(key, ownerNumber) {
  if (!key || key.fromMe) return false;
  const jids = [key.remoteJid, key.remoteJidAlt];
  if (jids.some((j) => String(j || "").endsWith("@g.us") || j === "status@broadcast")) return false;
  return jids.some((j) => String(j || "").endsWith("@s.whatsapp.net") && digits(j) === ownerNumber);
}

export function textOf(message) {
  const m = message?.ephemeralMessage?.message || message?.viewOnceMessage?.message || message || {};
  return (m.conversation || m.extendedTextMessage?.text || m.imageMessage?.caption || m.videoMessage?.caption || "").trim();
}

export function remember(history, role, content) {
  return [...history, { role, content }].slice(-MAX_TURNS);
}

export async function ask({ url, key, model, history, fetchImpl = fetch }) {
  const res = await fetchImpl(`${url}/chat/completions`, {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${key}` },
    body: JSON.stringify({ model, stream: false, messages: [{ role: "system", content: STYLE }, ...history] }),
    signal: AbortSignal.timeout(180_000),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.error?.message || `HTTP ${res.status}`);
  const text = body.choices?.[0]?.message?.content?.trim();
  if (!text) throw new Error("jawaban kosong");
  return text;
}
