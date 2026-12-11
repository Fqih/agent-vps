"use strict";
// All server text goes through textContent (titles come from YouTube and the AI): never raw HTML.
const $ = (id) => document.getElementById(id);
const el = (tag, props, ...kids) => {
  const node = Object.assign(document.createElement(tag), props || {});
  kids.forEach((k) => node.append(k));
  return node;
};
const STATUS = { queued: "antre", fetching: "mengunduh", transcribing: "transkrip", analyzing: "memilih momen",
  rendering: "render", ready_for_review: "siap review", failed: "gagal", approved: "approved", rejected: "ditolak",
  editing: "menunggu render", regenerating: "dibuat ulang", render_failed: "render gagal" };
const drafts = new Map(); // clip id -> unsaved edits, kept across refreshes
let busy = false;

async function api(method, path, body) {
  const res = await fetch(path, { method, headers: { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body) });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "HTTP " + res.status);
  return data;
}

function pill(status) {
  const cls = /failed|rejected/.test(status) ? "bad" : /approved|ready/.test(status) ? "ok" : "";
  return el("span", { className: "pill " + cls, textContent: STATUS[status] || status });
}

function draftFor(clip) {
  if (!drafts.has(clip.id)) drafts.set(clip.id, { hook: clip.hook, caption: clip.caption, lines: clip.lines.map((l) => ({ id: l.id, text: l.text })) });
  return drafts.get(clip.id);
}

async function review(clip, action, extra, card) {
  const err = card.querySelector(".err");
  err.textContent = "";
  try {
    await api("POST", "/api/klip/clips/" + clip.id + "/review", Object.assign({ action }, extra));
    drafts.delete(clip.id);
    await refresh(true);
  } catch (e) { err.textContent = e.message; }
}

function clipCard(clip) {
  const card = el("article", { className: "clip" });
  const media = clip.files["final.mp4"] || clip.files["preview.mp4"];
  if (media) card.append(el("video", { src: media, controls: true, preload: "metadata", playsInline: true,
    poster: clip.files["thumb.jpg"] || "" }));
  card.append(el("div", { className: "job-head" }, el("strong", { textContent: clip.title }), pill(clip.status)));
  if (clip.error_msg) card.append(el("p", { className: "err", textContent: clip.error_msg }));
  const editable = clip.status === "ready_for_review";
  if (editable) {
    const d = draftFor(clip);
    const hook = el("textarea", { rows: 2, maxLength: 120, value: d.hook });
    const cap = el("textarea", { rows: 4, maxLength: 2200, value: d.caption });
    hook.oninput = () => { d.hook = hook.value; };
    cap.oninput = () => { d.caption = cap.value; };
    const lines = el("div", { className: "lines" });
    d.lines.forEach((line) => {
      const box = el("textarea", { rows: 1, maxLength: 120, value: line.text });
      box.oninput = () => { line.text = box.value; };
      lines.append(box);
    });
    card.append(el("label", { className: "muted", textContent: "Hook" }), hook,
      el("label", { className: "muted", textContent: "Caption" }), cap,
      el("details", {}, el("summary", { className: "muted", textContent: "Baris subtitle" }), lines));
  } else {
    card.append(el("p", { textContent: clip.hook }), el("p", { className: "muted", textContent: clip.caption }));
  }
  const btns = el("div", { className: "btns" });
  const btn = (label, cls, fn) => btns.append(el("button", { type: "button", className: cls || "", textContent: label, onclick: fn }));
  if (editable) {
    btn("Approve", "go", () => review(clip, "approve", {}, card));
    btn("Simpan edit", "", () => { const d = drafts.get(clip.id);
      review(clip, "edit", { hook: d.hook, caption: d.caption, hashtags: clip.hashtags, lines: d.lines }, card); });
    btn("Buat ulang", "", () => review(clip, "regenerate", {}, card));
  }
  if (clip.status !== "rejected") btn("Tolak", "no", () => review(clip, "reject", {}, card));
  const out = clip.files["final.mp4"];
  if (clip.status === "approved" && out) {
    btns.append(el("a", { href: out + "&download=1", textContent: "Download mp4" }));
    btn("Salin caption", "", async () => {
      const text = clip.caption + "\n\n" + clip.hashtags.join(" ");
      try { await navigator.clipboard.writeText(text); } catch (e) { card.querySelector(".err").textContent = "Salin gagal; pilih teks manual"; }
    });
  }
  card.append(btns, el("p", { className: "err" }));
  return card;
}

function jobCard(job) {
  const sec = el("section", { className: "panel" });
  sec.append(el("div", { className: "job-head" }, el("h3", { textContent: job.title || job.url }), pill(job.status)));
  const active = !/ready_for_review|failed/.test(job.status);
  if (active) {
    sec.append(el("p", { className: "muted", textContent: (STATUS[job.stage || job.status] || job.status) + " " + Math.round(job.progress * 100) + "%" }),
      el("div", { className: "bar-track" }, el("div", { className: "bar-fill", style: "width:" + Math.round(job.progress * 100) + "%" })));
  }
  if (job.error_msg) sec.append(el("p", { className: "err", textContent: job.error_code + ": " + job.error_msg }));
  if (job.clips.length) sec.append(el("div", { className: "clips" }, ...job.clips.map(clipCard)));
  return sec;
}

function typing() { const a = document.activeElement; return a && /TEXTAREA|INPUT/.test(a.tagName) && a.closest("#jobs"); }

async function refresh(force) {
  if (busy || (!force && typing())) return; // do not rebuild the DOM under someone who is editing
  busy = true;
  try {
    const data = await api("GET", "/api/klip/jobs");
    const notes = [];
    if (!data.worker.online) notes.push("Worker offline: nyalakan klip-worker di laptop, job akan menunggu.");
    if (data.low_disk) notes.push("Disk VPS bebas kurang dari 5 GB: hapus klip lama.");
    $("banner").hidden = !notes.length;
    $("banner").textContent = notes.join(" ");
    $("jobs").replaceChildren(...data.jobs.map(jobCard));
  } catch (e) { $("banner").hidden = false; $("banner").textContent = "Gagal memuat: " + e.message; }
  busy = false;
}

$("new").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("formerr").textContent = "";
  try {
    await api("POST", "/api/klip/jobs", { url: $("url").value, count: +$("count").value, min_s: +$("min_s").value,
      max_s: +$("max_s").value, preset: $("preset").value, rights_note: $("rights").value });
    $("url").value = "";
    await refresh(true);
  } catch (e) { $("formerr").textContent = e.message; }
});

refresh(true);
setInterval(refresh, 5000);
