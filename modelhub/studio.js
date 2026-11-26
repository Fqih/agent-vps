// Arka Studio: generation and AI revision go through the hub; every edit, zoom and selection runs in the browser.
const $ = (id) => document.getElementById(id);
const view = $("view"), ctx = view.getContext("2d", { willReadFrequently: true });
const fx = $("fx"), wrap = $("wrap"), stage = $("stage"), overlay = $("overlay");
const MODEL_NAMES = { "ag/gemini-3.1-flash-image": "Nano Banana", "cx/gpt-image-2": "GPT Image 2" };
const SIZES = { "1024x1024": 1, "1536x1024": 1.5, "1024x1536": 2 / 3 };
const MAX_UNDO = 15, MAX_HISTORY = 40, MAX_SIDE = 2048, MIN_REGION = 256;
const REGION_HINT = " This picture is a crop of a larger image. Apply the change only to the subject in the middle and keep the "
  + "framing, perspective, lighting and the outer edges unchanged so the result can be pasted back seamlessly.";
const state = { mode: "native", code: null, tool: "pan", undo: [], redo: [], sel: null, draft: null, historyId: null, space: false,
  z: { s: 1, x: 0, y: 0 }, pointers: new Map(), pinch: null, pan: null, stroke: false };

// ---- canvas basics --------------------------------------------------------
function hasImage() { return !stage.hidden; }

function snapshot() {
  const c = document.createElement("canvas");
  c.width = view.width; c.height = view.height;
  c.getContext("2d").drawImage(view, 0, 0);
  return c;
}

// keep the stage, preview layer and overlay the same pixel size as the image
function sizeStage() {
  const { width: w, height: h } = view;
  Object.assign(stage.style, { width: `${w}px`, height: `${h}px` });
  fx.width = w; fx.height = h;
  overlay.setAttribute("viewBox", `0 0 ${w} ${h}`);
}

function restore(c) {
  view.width = c.width; view.height = c.height;
  ctx.drawImage(c, 0, 0);
  sizeStage();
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
  if (state.sel && !insideImage(state.sel)) clearSelection();
  syncButtons();
}

function syncButtons() {
  const on = hasImage();
  $("undo").disabled = !state.undo.length;
  $("redo").disabled = !state.redo.length;
  $("download").disabled = !on;
  $("revise-btn").disabled = state.mode === "code" ? !state.code : !on;
  $("apply-adjust").disabled = !on || !filterString();
  $("select-actions").hidden = !state.sel;
  $("opts-select").hidden = !(state.sel || state.tool === "lasso" || state.tool === "rect");
  $("revise-btn").textContent = state.mode === "code" ? "Revisi kode" : state.sel ? "Revisi area dipilih" : "Revisi dengan AI";
}

function show(img) {
  view.width = img.naturalWidth || img.width;
  view.height = img.naturalHeight || img.height;
  ctx.drawImage(img, 0, 0);
  stage.hidden = false;
  $("zoombar").hidden = false;
  $("placeholder").hidden = true;
  sizeStage();
  state.undo = []; state.redo = [];
  clearSelection(); resetAdjust(); fit();
}

function loadImage(src) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("gambar tidak bisa dibaca"));
    img.src = src;
  });
}

// ---- zoom and pan -----------------------------------------------------------
function applyZoom() {
  const { s, x, y } = state.z;
  stage.style.transform = `translate(${x}px, ${y}px) scale(${s})`;
  overlay.style.setProperty("--zs", s);  // keeps the selection outline the same width on screen
  $("zoom-level").textContent = `${Math.round(s * 100)}%`;
}

function fit() {
  const r = wrap.getBoundingClientRect();
  if (!r.width || !r.height) return;  // hidden behind the code or video view
  const s = Math.min(1, (r.width - 40) / view.width, (r.height - 40) / view.height);
  state.z = { s, x: (r.width - view.width * s) / 2, y: (r.height - view.height * s) / 2 };
  applyZoom();
}

// zoom by factor keeping the point (cx, cy), in wrap pixels, fixed on screen
function zoomAt(factor, cx, cy) {
  const z = state.z, s = Math.min(16, Math.max(0.05, z.s * factor)), k = s / z.s;
  state.z = { s, x: cx - (cx - z.x) * k, y: cy - (cy - z.y) * k };
  applyZoom();
}

function local(e) {
  const r = wrap.getBoundingClientRect();
  return { x: e.clientX - r.left, y: e.clientY - r.top };
}

// pointer position in image pixels
function point(e) {
  const p = local(e), { s, x, y } = state.z;
  return { x: Math.max(0, Math.min(view.width, (p.x - x) / s)), y: Math.max(0, Math.min(view.height, (p.y - y) / s)) };
}

wrap.addEventListener("wheel", (e) => {
  if (!hasImage()) return;
  e.preventDefault();
  const p = local(e);
  // the wheel zooms; a trackpad pinch arrives as ctrl+wheel with small deltas, so it gets a stronger factor
  const lines = e.deltaMode === 1 ? 40 : 1;
  zoomAt(Math.exp(-e.deltaY * lines * (e.ctrlKey ? 0.01 : 0.0015)), p.x, p.y);
}, { passive: false });

$("zoombar").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-zoom]");
  if (!btn) return;
  const r = wrap.getBoundingClientRect();
  if (btn.dataset.zoom === "fit") fit();
  else zoomAt(btn.dataset.zoom === "in" ? 1.25 : 0.8, r.width / 2, r.height / 2);
});

function pinchInfo() {
  const [a, b] = [...state.pointers.values()];
  return { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, mid: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 } };
}

// ---- pointer routing: two fingers pinch, the pan tool / space / middle button pans, otherwise the active tool ----
wrap.addEventListener("pointerdown", (e) => {
  if (!hasImage() || e.target.closest(".zoombar")) return;
  wrap.setPointerCapture(e.pointerId);
  state.pointers.set(e.pointerId, local(e));
  if (state.pointers.size === 2) {
    cancelDraft();
    state.pan = null;
    const { d, mid } = pinchInfo();
    state.pinch = { d, mid, z: { ...state.z } };
    return;
  }
  if (state.pointers.size > 2) return;
  if (state.tool === "pan" || state.space || e.button === 1) {
    state.pan = { ...local(e), z: { ...state.z } };
    wrap.classList.add("dragging");
    return;
  }
  if (e.button === 0) startTool(point(e));
});

wrap.addEventListener("pointermove", (e) => {
  if (!state.pointers.has(e.pointerId)) return;
  state.pointers.set(e.pointerId, local(e));
  if (state.pinch && state.pointers.size === 2) {
    const { d, mid } = pinchInfo(), p0 = state.pinch;
    const s = Math.min(16, Math.max(0.05, p0.z.s * d / p0.d));
    const ix = (p0.mid.x - p0.z.x) / p0.z.s, iy = (p0.mid.y - p0.z.y) / p0.z.s;  // image point under the first midpoint
    state.z = { s, x: mid.x - ix * s, y: mid.y - iy * s };
    applyZoom();
  } else if (state.pan) {
    const p = local(e);
    state.z = { ...state.pan.z, x: state.pan.z.x + p.x - state.pan.x, y: state.pan.z.y + p.y - state.pan.y };
    applyZoom();
  } else if (state.draft || state.stroke) moveTool(point(e));
});

function pointerEnd(e) {
  state.pointers.delete(e.pointerId);
  if (state.pointers.size < 2) state.pinch = null;
  if (state.pan && !state.pointers.size) { state.pan = null; wrap.classList.remove("dragging"); }
  if (!state.pointers.size) endTool();
}
wrap.addEventListener("pointerup", pointerEnd);
wrap.addEventListener("pointercancel", pointerEnd);

// ---- tools ----------------------------------------------------------------
function startTool(p) {
  if (state.tool === "text") return placeText(p);
  if (state.tool === "lasso" || state.tool === "rect") { state.draft = { kind: state.tool, start: p, pts: [p] }; return renderOverlay(); }
  if (state.tool === "brush") {
    checkpoint();
    ctx.save();
    if (state.sel) ctx.clip(selPath(state.sel));
    ctx.strokeStyle = $("brush-color").value;
    ctx.lineWidth = +$("brush-size").value / state.z.s;  // brush keeps its on-screen size at any zoom
    ctx.lineCap = ctx.lineJoin = "round";
    ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(p.x, p.y); ctx.stroke();
    state.stroke = true;
  }
}

function moveTool(p) {
  if (state.stroke) { ctx.lineTo(p.x, p.y); ctx.stroke(); return; }
  const d = state.draft;
  if (d.kind === "rect") {
    const a = d.start;
    d.pts = [a, { x: p.x, y: a.y }, p, { x: a.x, y: p.y }];
  } else {
    const last = d.pts.at(-1);
    if (Math.hypot(p.x - last.x, p.y - last.y) * state.z.s > 3) d.pts = [...d.pts, p];
  }
  renderOverlay();
}

function endTool() {
  if (state.stroke) { ctx.restore(); state.stroke = false; syncButtons(); }
  if (!state.draft) return;
  const pts = state.draft.pts;
  state.draft = null;
  const box = bounds(pts);
  if (pts.length >= 3 && box.w * state.z.s > 8 && box.h * state.z.s > 8) setSelection(pts);
  else renderOverlay();
}

function cancelDraft() {
  if (state.stroke) { ctx.restore(); state.stroke = false; }
  state.draft = null;
  renderOverlay();
}

document.querySelectorAll("button[data-tool]").forEach((btn) => btn.addEventListener("click", () => {
  state.tool = btn.dataset.tool;
  wrap.dataset.tool = state.tool;
  document.querySelectorAll("button[data-tool]").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
  $("opts-brush").hidden = state.tool !== "brush";
  $("opts-text").hidden = state.tool !== "text";
  syncButtons();
}));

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

// ---- selection --------------------------------------------------------------
function bounds(pts) {
  const xs = pts.map((p) => p.x), ys = pts.map((p) => p.y);
  const x = Math.min(...xs), y = Math.min(...ys);
  return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y };
}

function selPath(pts, dx = 0, dy = 0) {
  const path = new Path2D();
  pts.forEach((p, i) => (i ? path.lineTo(p.x - dx, p.y - dy) : path.moveTo(p.x - dx, p.y - dy)));
  path.closePath();
  return path;
}

function pathData(pts, close = true) {
  return pts.map((p, i) => `${i ? "L" : "M"}${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(" ") + (close ? " Z" : "");
}

function insideImage(pts) { return pts.every((p) => p.x <= view.width && p.y <= view.height); }

function renderOverlay() {
  const pts = state.draft?.pts || state.sel;
  if (!pts) { overlay.innerHTML = ""; return; }
  const d = pathData(pts, !state.draft || state.draft.kind === "rect");
  overlay.innerHTML = `<path class="sel-fill" d="${d}"/><path class="sel-under" d="${d}"/><path class="sel-ants" d="${d}"/>`;
}

function setSelection(pts) {
  state.sel = pts;
  renderOverlay();
  previewAdjust();
  status("Area dipilih. Tulis instruksi revisi, atau pakai kuas dan penyesuaian di area ini.");
}

function clearSelection() {
  state.sel = null;
  state.draft = null;
  renderOverlay();
  previewAdjust();
}

$("clear-sel").addEventListener("click", clearSelection);
$("crop-sel").addEventListener("click", () => {
  if (!state.sel) return;
  const b = bounds(state.sel);
  checkpoint();
  const src = snapshot();
  view.width = Math.max(1, Math.round(b.w)); view.height = Math.max(1, Math.round(b.h));
  ctx.drawImage(src, b.x, b.y, b.w, b.h, 0, 0, view.width, view.height);
  sizeStage(); clearSelection(); fit();
});

// ---- transforms and download ----------------------------------------------------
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
  sizeStage(); clearSelection();
  if (rotate) fit();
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
  if (e.target.closest("input, textarea, select")) return;
  if (e.code === "Space" && !state.space) { state.space = true; wrap.dataset.tool = "pan"; e.preventDefault(); return; }
  if (!hasImage()) return;
  const r = wrap.getBoundingClientRect();
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
    e.preventDefault();
    if (e.shiftKey) step("redo", "undo"); else step("undo", "redo");
  } else if (e.key === "Escape") clearSelection();
  else if (e.key === "+" || e.key === "=") zoomAt(1.25, r.width / 2, r.height / 2);
  else if (e.key === "-") zoomAt(0.8, r.width / 2, r.height / 2);
  else if (e.key === "0") fit();
});
document.addEventListener("keyup", (e) => { if (e.code === "Space") { state.space = false; wrap.dataset.tool = state.tool; } });
window.addEventListener("resize", () => { if (hasImage()) fit(); });

// ---- adjustments: previewed with CSS filter (clipped to the selection), baked into pixels on apply ----
const ADJUST = { brightness: (v) => `brightness(${v}%)`, contrast: (v) => `contrast(${v}%)`, saturate: (v) => `saturate(${v}%)`,
  blur: (v) => `blur(${v}px)` };
const NEUTRAL = { brightness: 100, contrast: 100, saturate: 100, blur: 0 };

function filterString() {
  return Object.keys(ADJUST).filter((k) => +$(k).value !== NEUTRAL[k]).map((k) => ADJUST[k]($(k).value)).join(" ");
}

function previewAdjust() {
  const filter = filterString();
  if (state.sel && filter) {
    // a filtered copy on top, clipped to the selection, so only that area previews the change
    fx.getContext("2d").drawImage(view, 0, 0);
    Object.assign(fx.style, { filter, clipPath: `path("${pathData(state.sel)}")` });
    fx.hidden = false;
    view.style.filter = "";
  } else {
    fx.hidden = true;
    view.style.filter = filter;
  }
  syncButtons();
}

function bake() {
  const filter = filterString();
  if (!filter || !hasImage()) return;
  checkpoint();
  const src = snapshot();
  ctx.save();
  if (state.sel) ctx.clip(selPath(state.sel));
  else ctx.clearRect(0, 0, view.width, view.height);
  ctx.filter = filter;
  ctx.drawImage(src, 0, 0);
  ctx.restore();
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

// ---- status and busy ------------------------------------------------------
function status(text, error = false) {
  $("status").textContent = text;
  $("status").classList.toggle("error", error);
}

function busy(text) {
  $("busy").hidden = !text;
  if (text) $("busy-text").textContent = text;
  document.querySelectorAll("#gen button, #revise button, #code-gen button, #code-run").forEach((b) => { b.disabled = Boolean(text); });
  if (!text) syncButtons();
}

// ---- server calls ---------------------------------------------------------
async function requestImage(body) {
  const res = await fetch("/api/studio/image", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data.image;
}

// a canvas as a data URL the router accepts, scaled down when it is huge
function upload(src) {
  const scale = Math.min(1, MAX_SIDE / Math.max(src.width, src.height));
  let out = src;
  if (scale < 1) {
    out = document.createElement("canvas");
    out.width = Math.round(src.width * scale); out.height = Math.round(src.height * scale);
    out.getContext("2d").drawImage(src, 0, 0, out.width, out.height);
  }
  const png = out.toDataURL("image/png");
  return png.length < 10_000_000 ? png : out.toDataURL("image/jpeg", 0.9);
}

function sizeFor(w, h) {
  const ratio = w / h;
  return Object.keys(SIZES).reduce((best, k) => (Math.abs(Math.log(SIZES[k] / ratio)) < Math.abs(Math.log(SIZES[best] / ratio)) ? k : best));
}

// the area sent for a regional revision: the selection plus context, reshaped to an output aspect the models produce
function regionBox() {
  const b = bounds(state.sel), pad = Math.max(b.w, b.h) * 0.18;
  let w = Math.max(MIN_REGION, b.w + pad * 2), h = Math.max(MIN_REGION, b.h + pad * 2);
  const size = sizeFor(w, h), ratio = SIZES[size];
  if (w / h < ratio) w = h * ratio; else h = w / ratio;
  w = Math.min(w, view.width); h = Math.min(h, view.height);
  const cx = b.x + b.w / 2, cy = b.y + b.h / 2;
  const x = Math.max(0, Math.min(view.width - w, cx - w / 2)), y = Math.max(0, Math.min(view.height - h, cy - h / 2));
  return { x: Math.round(x), y: Math.round(y), w: Math.round(w), h: Math.round(h), size };
}

function cropCanvas(box) {
  const c = document.createElement("canvas");
  c.width = box.w; c.height = box.h;
  c.getContext("2d").drawImage(view, box.x, box.y, box.w, box.h, 0, 0, box.w, box.h);
  return c;
}

// paste the model's answer back inside the selection only, with a soft edge
function pasteRegion(img, box, pts) {
  const feather = Math.max(2, Math.min(box.w, box.h) * 0.012);
  const mask = document.createElement("canvas");
  mask.width = box.w; mask.height = box.h;
  const m = mask.getContext("2d");
  m.filter = `blur(${feather}px)`;
  m.fill(selPath(pts, box.x, box.y));
  const patch = document.createElement("canvas");
  patch.width = box.w; patch.height = box.h;
  const p = patch.getContext("2d");
  p.drawImage(img, 0, 0, box.w, box.h);
  p.globalCompositeOperation = "destination-in";
  p.drawImage(mask, 0, 0);
  checkpoint();
  ctx.drawImage(patch, box.x, box.y);
}

async function run(label, body, apply, kind) {
  busy(label);
  status("");
  const started = performance.now();
  try {
    const img = await loadImage(await requestImage(body));
    apply(img);
    syncButtons();
    status(`${kind === "generate" ? "Gambar" : "Revisi"} selesai dalam ${((performance.now() - started) / 1000).toFixed(0)} dtk lewat ${MODEL_NAMES[body.model] || body.model}.`);
    await saveHistory({ prompt: body.prompt.replace(REGION_HINT, ""), model: body.model, kind });
  } catch (err) {
    status(`Gagal: ${err.message}`, true);
  } finally {
    busy("");
  }
}

$("gen").addEventListener("submit", (e) => {
  e.preventDefault();
  run("Membuat gambar", { model: $("model").value, prompt: $("prompt").value, size: $("size").value }, show, "generate");
});

$("revise").addEventListener("submit", (e) => {
  e.preventDefault();
  if (state.mode === "code") return reviseCode($("instruction").value.trim());
  if (!hasImage()) return;
  bake();
  const model = $("model").value, instruction = $("instruction").value;
  if (state.sel) {
    const box = regionBox(), pts = state.sel;
    return run("AI merevisi area dipilih", { model, prompt: instruction + REGION_HINT, image: upload(cropCanvas(box)), size: box.size },
      (img) => pasteRegion(img, box, pts), "revise");
  }
  run("AI sedang merevisi", { model, prompt: instruction, image: upload(view), size: sizeFor(view.width, view.height) },
    (img) => { checkpoint(); restore(img); clearSelection(); fit(); }, "revise");
});

$("open").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  const url = URL.createObjectURL(file);
  try {
    show(await loadImage(url));
    status(`Dibuka: ${file.name}`);
    await saveHistory({ prompt: file.name, model: "upload", kind: "upload" });
  } catch (err) {
    status(`Gagal membuka: ${err.message}`, true);
  } finally {
    URL.revokeObjectURL(url);
  }
});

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

// blob: the thumbnail to keep, the canvas by default (videos pass their poster frame)
async function saveHistory(meta, blob = null) {
  try {
    blob ||= await new Promise((r) => view.toBlob(r, "image/png"));
    const id = await tx("readwrite", (s) => s.add({ ...meta, at: Date.now(), blob }));
    const keys = await tx("readonly", (s) => s.getAllKeys());
    const extra = keys.slice(0, Math.max(0, keys.length - MAX_HISTORY));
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
  if (!items.length) return;
  $("history").replaceChildren(...items.map((item, i) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.dataset.id = item.id;
    btn.title = `${({ revise: "Revisi", upload: "Dibuka", code: "Kode" })[item.kind] || "Dibuat"}: ${item.prompt}`;
    btn.setAttribute("aria-current", String(item.id === state.historyId));
    if (item.code) btn.dataset.badge = item.output === "video" ? "Video" : item.lang === "svg" ? "SVG" : "JS";
    const img = document.createElement("img");
    img.alt = item.prompt;
    img.src = thumbUrls[i];
    btn.append(img);
    return btn;
  }).reverse());
}

$("history").addEventListener("click", async (e) => {
  const btn = e.target.closest("button[data-id]");
  if (!btn) return;
  const item = await tx("readonly", (s) => s.get(+btn.dataset.id));
  if (item.code) return openCodeItem(item);
  const url = URL.createObjectURL(item.blob);
  try {
    show(await loadImage(url));
    state.historyId = item.id;
    if (item.kind !== "upload") $("prompt").value = item.prompt;
    renderHistory();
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
