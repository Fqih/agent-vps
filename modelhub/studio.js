// Arka Studio: generation and AI revision go through the hub, every edit runs on this canvas in the browser.
const $ = (id) => document.getElementById(id);
const view = $("view"), ctx = view.getContext("2d", { willReadFrequently: true });
const MODEL_NAMES = { "ag/gemini-3.1-flash-image": "Nano Banana", "cx/gpt-image-2": "GPT Image 2" };
const MAX_UNDO = 15, MAX_HISTORY = 40, MAX_SIDE = 2048;
const state = { tool: "none", undo: [], redo: [], crop: null, drag: null, historyId: null };

// ---- canvas basics --------------------------------------------------------
function hasImage() { return !view.hidden; }

function snapshot() {
  const c = document.createElement("canvas");
  c.width = view.width; c.height = view.height;
  c.getContext("2d").drawImage(view, 0, 0);
  return c;
}

function restore(c) {
  view.width = c.width; view.height = c.height;
  ctx.drawImage(c, 0, 0);
}

// call before every change so it can be undone
function checkpoint() {
  state.undo = [...state.undo.slice(-(MAX_UNDO - 1)), snapshot()];
  state.redo = [];
  syncButtons();
}

function step(from, to) {
  if (!state[from].length) return;
  state[to] = [...state[to], snapshot()];
  restore(state[from].at(-1));
  state[from] = state[from].slice(0, -1);
  syncButtons();
}

function syncButtons() {
  const on = hasImage();
  $("undo").disabled = !state.undo.length;
  $("redo").disabled = !state.redo.length;
  $("download").disabled = !on;
  $("revise-btn").disabled = !on;
  $("apply-adjust").disabled = !on || !filterString();
  $("apply-crop").disabled = !state.crop;
}

function show(img) {
  view.width = img.naturalWidth || img.width;
  view.height = img.naturalHeight || img.height;
  ctx.drawImage(img, 0, 0);
  view.hidden = false;
  $("placeholder").hidden = true;
  state.undo = []; state.redo = []; clearCrop(); resetAdjust();
}

function loadImage(src) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("gambar tidak bisa dibaca"));
    img.src = src;
  });
}

// pointer position in canvas pixels, whatever size the canvas is drawn at
function point(e) {
  const r = view.getBoundingClientRect();
  return { x: (e.clientX - r.left) * (view.width / r.width), y: (e.clientY - r.top) * (view.height / r.height) };
}

// ---- status and busy ------------------------------------------------------
function status(text, error = false) {
  $("status").textContent = text;
  $("status").classList.toggle("error", error);
}

function busy(text) {
  $("busy").hidden = !text;
  if (text) $("busy-text").textContent = text;
  document.querySelectorAll("#gen button, #revise button").forEach((b) => { b.disabled = Boolean(text) || (b.id === "revise-btn" && !hasImage()); });
}

// ---- server calls ---------------------------------------------------------
async function requestImage(body) {
  const res = await fetch("/api/studio/image", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data.image;
}

// the canvas as a data URL the router accepts, scaled down when it is huge
function canvasForUpload() {
  const scale = Math.min(1, MAX_SIDE / Math.max(view.width, view.height));
  let src = view;
  if (scale < 1) {
    src = document.createElement("canvas");
    src.width = Math.round(view.width * scale); src.height = Math.round(view.height * scale);
    src.getContext("2d").drawImage(view, 0, 0, src.width, src.height);
  }
  const png = src.toDataURL("image/png");
  return png.length < 10_000_000 ? png : src.toDataURL("image/jpeg", 0.9);
}

function sizeFor(w, h) {
  const ratio = w / h;
  return ratio > 1.2 ? "1536x1024" : ratio < 0.83 ? "1024x1536" : "1024x1024";
}

async function run(label, body, kind) {
  busy(label);
  status("");
  const started = performance.now();
  try {
    const img = await loadImage(await requestImage(body));
    if (kind === "revise" && hasImage()) checkpoint();
    if (kind === "revise") restore(img); else show(img);
    view.hidden = false; $("placeholder").hidden = true;
    syncButtons();
    status(`${kind === "revise" ? "Revisi" : "Gambar"} selesai dalam ${((performance.now() - started) / 1000).toFixed(0)} dtk lewat ${MODEL_NAMES[body.model] || body.model}.`);
    await saveHistory({ prompt: body.prompt, model: body.model, kind });
  } catch (err) {
    status(`Gagal: ${err.message}`, true);
  } finally {
    busy("");
  }
}

$("gen").addEventListener("submit", (e) => {
  e.preventDefault();
  run("Membuat gambar", { model: $("model").value, prompt: $("prompt").value, size: $("size").value }, "generate");
});

$("revise").addEventListener("submit", (e) => {
  e.preventDefault();
  if (!hasImage()) return;
  bake();
  run("AI sedang merevisi", { model: $("model").value, prompt: $("instruction").value, image: canvasForUpload(),
    size: sizeFor(view.width, view.height) }, "revise");
});

$("open").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  const url = URL.createObjectURL(file);
  try {
    show(await loadImage(url));
    syncButtons();
    status(`Dibuka: ${file.name}`);
    await saveHistory({ prompt: file.name, model: "upload", kind: "upload" });
  } catch (err) {
    status(`Gagal membuka: ${err.message}`, true);
  } finally {
    URL.revokeObjectURL(url);
  }
});

// ---- tools ----------------------------------------------------------------
document.querySelectorAll("[data-tool]").forEach((btn) => btn.addEventListener("click", () => {
  state.tool = btn.dataset.tool;
  view.dataset.tool = state.tool;
  document.querySelectorAll("button[data-tool]").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
  ["brush", "text", "crop"].forEach((t) => { $(`opts-${t}`).hidden = t !== state.tool; });
  if (state.tool !== "crop") clearCrop();
}));

view.addEventListener("pointerdown", (e) => {
  if (!hasImage() || state.tool === "none") return;
  const p = point(e);
  if (state.tool === "text") return placeText(p);
  view.setPointerCapture(e.pointerId);
  if (state.tool === "brush") {
    checkpoint();
    ctx.strokeStyle = $("brush-color").value;
    ctx.lineWidth = +$("brush-size").value * (view.width / view.getBoundingClientRect().width);
    ctx.lineCap = ctx.lineJoin = "round";
    ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(p.x, p.y); ctx.stroke();
  }
  state.drag = p;
});

view.addEventListener("pointermove", (e) => {
  if (!state.drag) return;
  const p = point(e);
  if (state.tool === "brush") { ctx.lineTo(p.x, p.y); ctx.stroke(); return; }
  if (state.tool === "crop") setCrop(state.drag, p);
});

view.addEventListener("pointerup", () => { state.drag = null; syncButtons(); });

function placeText(p) {
  const text = $("text-value").value.trim();
  if (!text) return status("Isi teksnya dulu di panel Teks.", true);
  checkpoint();
  ctx.font = `700 ${$("text-size").value}px "Instrument Sans", system-ui, sans-serif`;
  ctx.fillStyle = $("text-color").value;
  ctx.textBaseline = "middle";
  ctx.shadowColor = "rgb(0 0 0 / .35)"; ctx.shadowBlur = 6;
  ctx.fillText(text, p.x, p.y);
  ctx.shadowColor = "transparent"; ctx.shadowBlur = 0;
}

function setCrop(a, b) {
  const x = Math.max(0, Math.min(a.x, b.x)), y = Math.max(0, Math.min(a.y, b.y));
  const w = Math.min(view.width, Math.max(a.x, b.x)) - x, h = Math.min(view.height, Math.max(a.y, b.y)) - y;
  state.crop = w > 8 && h > 8 ? { x, y, w, h } : null;
  const box = $("crop-box");
  box.hidden = !state.crop;
  if (!state.crop) return;
  const r = view.getBoundingClientRect(), wrap = $("wrap").getBoundingClientRect(), k = r.width / view.width;
  Object.assign(box.style, { left: `${r.left - wrap.left + x * k}px`, top: `${r.top - wrap.top + y * k}px`,
    width: `${w * k}px`, height: `${h * k}px` });
}

function clearCrop() { state.crop = null; $("crop-box").hidden = true; }

$("apply-crop").addEventListener("click", () => {
  if (!state.crop) return;
  checkpoint();
  const { x, y, w, h } = state.crop, src = snapshot();
  view.width = Math.round(w); view.height = Math.round(h);
  ctx.drawImage(src, x, y, w, h, 0, 0, view.width, view.height);
  clearCrop(); syncButtons();
});

function transform(rotate, flipX, flipY) {
  checkpoint();
  const src = snapshot();
  if (rotate) { view.width = src.height; view.height = src.width; }
  ctx.save();
  ctx.translate(view.width / 2, view.height / 2);
  if (rotate) ctx.rotate(Math.PI / 2);
  ctx.scale(flipX ? -1 : 1, flipY ? -1 : 1);
  ctx.drawImage(src, -src.width / 2, -src.height / 2);
  ctx.restore();
  clearCrop();
}

async function download() {
  bake();
  const blob = await new Promise((r) => view.toBlob(r, "image/png"));
  const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: `arka-${Date.now()}.png` });
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

document.querySelectorAll("[data-act]").forEach((btn) => btn.addEventListener("click", () => {
  if (!hasImage()) return;
  ({ rotate: () => transform(true), flipx: () => transform(false, true), flipy: () => transform(false, false, true),
    undo: () => step("undo", "redo"), redo: () => step("redo", "undo"), download })[btn.dataset.act]();
}));

document.addEventListener("keydown", (e) => {
  if (!(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== "z" || e.target.closest("input, textarea")) return;
  e.preventDefault();
  if (e.shiftKey) step("redo", "undo"); else step("undo", "redo");
});

// ---- adjustments: previewed with CSS filter, baked into pixels on apply ----
const ADJUST = { brightness: (v) => `brightness(${v}%)`, contrast: (v) => `contrast(${v}%)`, saturate: (v) => `saturate(${v}%)`,
  blur: (v) => `blur(${v}px)` };
const NEUTRAL = { brightness: 100, contrast: 100, saturate: 100, blur: 0 };

function filterString() {
  return Object.keys(ADJUST).filter((k) => +$(k).value !== NEUTRAL[k]).map((k) => ADJUST[k]($(k).value)).join(" ");
}

function previewAdjust() {
  view.style.filter = filterString();
  syncButtons();
}

function bake() {
  const filter = filterString();
  if (!filter || !hasImage()) return;
  checkpoint();
  const src = snapshot();
  ctx.clearRect(0, 0, view.width, view.height);
  ctx.filter = filter;
  ctx.drawImage(src, 0, 0);
  ctx.filter = "none";
  resetAdjust();
}

function resetAdjust() {
  Object.entries(NEUTRAL).forEach(([k, v]) => { $(k).value = v; $(k).nextElementSibling.value = v; });
  previewAdjust();
}

document.querySelectorAll(".slider input").forEach((input) => input.addEventListener("input", () => {
  input.nextElementSibling.value = input.value;
  if (input.id in ADJUST) previewAdjust();
}));
$("apply-adjust").addEventListener("click", bake);
$("reset-adjust").addEventListener("click", resetAdjust);

// ---- history in IndexedDB (this browser only) -----------------------------
let dbPromise = null;
function db() {
  dbPromise ||= new Promise((resolve, reject) => {
    const req = indexedDB.open("arka-studio", 1);
    req.onupgradeneeded = () => req.result.createObjectStore("items", { keyPath: "id", autoIncrement: true });
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
  return dbPromise;
}

function tx(mode, fn) {
  return db().then((d) => new Promise((resolve, reject) => {
    const t = d.transaction("items", mode), result = fn(t.objectStore("items"));
    t.oncomplete = () => resolve(result?.result ?? result);
    t.onerror = () => reject(t.error);
  }));
}

async function saveHistory(meta) {
  try {
    const blob = await new Promise((r) => view.toBlob(r, "image/png"));
    const id = await tx("readwrite", (s) => s.add({ ...meta, at: Date.now(), blob }));
    const items = await tx("readonly", (s) => s.getAllKeys());
    const extra = items.slice(0, Math.max(0, items.length - MAX_HISTORY));
    if (extra.length) await tx("readwrite", (s) => extra.forEach((k) => s.delete(k)));
    state.historyId = id;
    renderHistory();
  } catch (err) {
    status(`Riwayat tidak tersimpan: ${err.message}`, true);
  }
}

let thumbUrls = [];
async function renderHistory() {
  let items = [];
  try { items = await tx("readonly", (s) => s.getAll()); } catch { return; }
  thumbUrls.forEach(URL.revokeObjectURL);
  thumbUrls = items.map((i) => URL.createObjectURL(i.blob));
  const box = $("history");
  if (!items.length) return;
  box.replaceChildren(...[...items].reverse().map((item) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.dataset.id = item.id;
    btn.title = `${item.kind === "revise" ? "Revisi" : item.kind === "upload" ? "Dibuka" : "Dibuat"}: ${item.prompt}`;
    btn.setAttribute("aria-current", String(item.id === state.historyId));
    const img = document.createElement("img");
    img.alt = item.prompt;
    img.src = thumbUrls[items.indexOf(item)];
    btn.append(img);
    return btn;
  }));
}

$("history").addEventListener("click", async (e) => {
  const btn = e.target.closest("button[data-id]");
  if (!btn) return;
  const item = await tx("readonly", (s) => s.get(+btn.dataset.id));
  const url = URL.createObjectURL(item.blob);
  try {
    show(await loadImage(url));
    state.historyId = item.id;
    if (item.kind !== "upload") $("prompt").value = item.prompt;
    syncButtons(); renderHistory();
  } finally {
    URL.revokeObjectURL(url);
  }
});

// ---- boot -----------------------------------------------------------------
fetch("/api/studio").then((r) => r.json()).then(({ models }) => {
  $("model").innerHTML = models.map((m) => `<option value="${m}">${MODEL_NAMES[m] || m}</option>`).join("");
}).catch(() => status("Daftar model studio gagal dimuat.", true));
renderHistory();
syncButtons();
