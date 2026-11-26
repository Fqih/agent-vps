import test from "node:test";
import assert from "node:assert/strict";
import { ask, isOwner, remember, textOf, MAX_TURNS } from "./arka.js";

const OWNER = "6281292126827";

test("answers only the owner in a direct chat", () => {
  assert.ok(isOwner({ remoteJid: `${OWNER}@s.whatsapp.net` }, OWNER));
  assert.ok(isOwner({ remoteJid: "1234567890@lid", remoteJidAlt: `${OWNER}@s.whatsapp.net` }, OWNER));
  assert.ok(isOwner({ remoteJid: `${OWNER}:12@s.whatsapp.net` }, OWNER));
  assert.ok(!isOwner({ remoteJid: "6289999999999@s.whatsapp.net" }, OWNER));
  assert.ok(!isOwner({ remoteJid: "1234567890@lid" }, OWNER));
  assert.ok(!isOwner({ remoteJid: `${OWNER}@s.whatsapp.net`, fromMe: true }, OWNER));
  assert.ok(!isOwner({ remoteJid: "120363@g.us", remoteJidAlt: `${OWNER}@s.whatsapp.net` }, OWNER));
  assert.ok(!isOwner(undefined, OWNER));
});

test("extracts text from plain, extended, captioned and ephemeral messages", () => {
  assert.equal(textOf({ conversation: " hai " }), "hai");
  assert.equal(textOf({ extendedTextMessage: { text: "link" } }), "link");
  assert.equal(textOf({ imageMessage: { caption: "ini apa" } }), "ini apa");
  assert.equal(textOf({ ephemeralMessage: { message: { conversation: "x" } } }), "x");
  assert.equal(textOf({ audioMessage: {} }), "");
  assert.equal(textOf(null), "");
});

test("history keeps the last turns without mutating", () => {
  const start = [];
  let h = start;
  for (let i = 0; i < MAX_TURNS + 5; i++) h = remember(h, "user", String(i));
  assert.equal(h.length, MAX_TURNS);
  assert.equal(h[0].content, "5");
  assert.equal(start.length, 0);
});

test("ask sends the WhatsApp style and returns the answer", async () => {
  let sent;
  const fetchImpl = async (url, init) => {
    sent = { url, init: { ...init, body: JSON.parse(init.body) } };
    return { ok: true, json: async () => ({ choices: [{ message: { content: " halo " } }] }) };
  };
  const out = await ask({ url: "http://gw/v1", key: "k", model: "arka", history: [{ role: "user", content: "hai" }], fetchImpl });
  assert.equal(out, "halo");
  assert.equal(sent.url, "http://gw/v1/chat/completions");
  assert.equal(sent.init.headers.Authorization, "Bearer k");
  assert.equal(sent.init.body.stream, false);
  assert.equal(sent.init.body.messages[0].role, "system");
  assert.equal(sent.init.body.messages[1].content, "hai");
});

test("ask surfaces gateway errors", async () => {
  const fetchImpl = async () => ({ ok: false, status: 502, json: async () => ({ error: { message: "semua model gagal" } }) });
  await assert.rejects(ask({ url: "u", key: "k", model: "arka", history: [], fetchImpl }), /semua model gagal/);
});
