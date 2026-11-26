// Arka on WhatsApp: runs as a linked device of the bot number and answers only OWNER_NUMBER.
// First run prints a pairing code; enter it on the bot phone under Linked devices > Link with phone number.
import makeWASocket, { Browsers, DisconnectReason, fetchLatestBaileysVersion, useMultiFileAuthState } from "baileys";
import { readdirSync, rmSync, writeFileSync } from "node:fs";
import pino from "pino";
import { ask, isOwner, remember, textOf } from "./arka.js";

const env = (name, fallback) => {
  const value = process.env[name] ?? fallback;
  if (value === undefined || value === "") throw new Error(`${name} is not set`);
  return value;
};
const BOT = env("BOT_NUMBER").replace(/\D/g, "");
const OWNER = env("OWNER_NUMBER").replace(/\D/g, "");
const GATEWAY = { url: env("ARKA_URL", "http://127.0.0.1:8095/v1"), key: env("ARKA_KEY"), model: env("ARKA_MODEL", "arka") };
const AUTH_DIR = env("AUTH_DIR", "/data/auth");
const log = pino({ level: process.env.LOG_LEVEL || "info" });

const histories = new Map(); // chat jid -> recent turns, in memory only
const queues = new Map(); // chat jid -> promise chain, so turns stay in order

async function handle(sock, msg) {
  const jid = msg.key.remoteJid;
  const text = textOf(msg.message);
  await sock.readMessages([msg.key]).catch(() => {});
  if (!text) return sock.sendMessage(jid, { text: "Arka baru bisa membaca teks (atau caption gambar)." });
  if (text === "/reset") {
    histories.set(jid, []);
    return sock.sendMessage(jid, { text: "Percakapan direset." });
  }
  const history = remember(histories.get(jid) || [], "user", text);
  await sock.sendPresenceUpdate("composing", jid).catch(() => {});
  try {
    const answer = await ask({ ...GATEWAY, history });
    histories.set(jid, remember(history, "assistant", answer));
    await sock.sendMessage(jid, { text: answer });
  } catch (err) {
    log.warn({ err: err.message }, "gateway failed");
    await sock.sendMessage(jid, { text: `Arka error: ${err.message}` });
  } finally {
    await sock.sendPresenceUpdate("paused", jid).catch(() => {});
  }
}

async function start() {
  const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  const { version } = await fetchLatestBaileysVersion();
  const sock = makeWASocket({ version, auth: state, logger: log.child({ level: "warn" }), browser: Browsers.ubuntu("Chrome"),
    markOnlineOnConnect: false, syncFullHistory: false });
  let asked = false;

  sock.ev.on("creds.update", saveCreds);
  sock.ev.on("connection.update", async ({ connection, lastDisconnect, qr }) => {
    if (qr) writeFileSync(`${AUTH_DIR}/qr.txt`, qr); // fallback: render and scan instead of the code
    if (qr && !sock.authState.creds.registered && !asked) {
      asked = true;
      const code = await sock.requestPairingCode(BOT);
      log.info(`PAIRING CODE for ${BOT}: ${code.match(/.{1,4}/g).join("-")}`);
    }
    if (connection === "open") {
      rmSync(`${AUTH_DIR}/qr.txt`, { force: true });
      log.info("connected");
    }
    if (connection === "close") {
      const status = lastDisconnect?.error?.output?.statusCode;
      if (status === DisconnectReason.loggedOut) {
        // stale or half-finished pairing: wipe it so the restart asks for a fresh pairing code
        log.error("logged out: clearing auth, a new pairing code follows after restart");
        for (const f of readdirSync(AUTH_DIR)) rmSync(`${AUTH_DIR}/${f}`, { recursive: true, force: true });
        process.exit(1);
      }
      log.warn({ status }, "connection closed, reconnecting");
      setTimeout(start, 3000);
    }
  });
  sock.ev.on("messages.upsert", ({ messages, type }) => {
    if (type !== "notify") return;
    for (const msg of messages) {
      if (!isOwner(msg.key, OWNER)) continue;
      const jid = msg.key.remoteJid;
      const next = (queues.get(jid) || Promise.resolve()).then(() => handle(sock, msg)).catch((err) => log.error(err));
      queues.set(jid, next);
    }
  });
}

start().catch((err) => {
  log.error(err);
  process.exit(1);
});
