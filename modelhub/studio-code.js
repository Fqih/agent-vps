// Code Studio: a text model writes SVG or Canvas code, the browser runs it in a sandboxed iframe with no network,
// images land on the shared studio canvas (so every manual tool works on them) and videos play and export locally.
const PRESETS = {
  image: { "1080x1080": "1:1 Persegi", "1920x1080": "16:9 Lanskap", "1080x1920": "9:16 Story", "1240x1754": "Poster / diagram" },
  video: { "1920x1080": "16:9 HD", "1080x1920": "9:16 Reels" },
};
const FPS = 30, RENDER_TIMEOUT = 20000, PREFERRED_MODEL = /claude-opus|gpt-6\.2-astra|deepseek-reasoner|flash-code/;
const code = { output: "image", tab: "preview", controller: null, runner: null, t: 0, playing: false, recording: false };
const body = document.body;

function systemPrompt(output, w, h, d) {
  const common = "No DOM access, no network, no external images or fonts (use system font stacks), no Math.random or Date: "
    + "use a small seeded PRNG so every run gives the same picture. Visible text follows the language of the user's request.";
  if (output === "video") {
    return "You are a motion designer who animates with code. Reply with exactly one ```js fenced block and nothing else.\n"
      + `Define function renderFrame(ctx, t, duration, width, height) that paints the complete frame at time t seconds `
      + `(0 <= t <= duration) on a ${w}x${h} canvas with the 2D context. The animation lasts ${d} seconds and is recorded at ${FPS} fps.\n`
      + "It must be deterministic: the same t always gives the same frame, and no state may carry between calls "
      + "(precompute constants once at top level). Paint the whole background on every call. Use easing, layered motion "
      + "and a clear beginning, middle and end; loop seamlessly when it suits the idea.\n" + common;
  }
  return "You are a generative artist who draws with code. Reply with exactly one fenced code block and nothing else.\n"
    + `Pick the better format for the request:\n- \`\`\`svg: one self-contained <svg> with xmlns, width="${w}" height="${h}" `
    + `viewBox="0 0 ${w} ${h}"; gradients, filters, paths and text are fine; no <script>, <foreignObject>, <image> or links.\n`
    + `- \`\`\`js: for procedural detail (noise, particles, thousands of shapes) define function draw(ctx, width, height) `
    + `that paints a ${w}x${h} canvas with the 2D context.\n`
    + "Fill the whole frame unless transparency is asked for, and aim for polished, detailed artwork.\n" + common;
}

// ---- model list from the hub catalog --------------------------------------
async function fillCodeModels() {
  try {
    const { models } = await loadModels();
    const groups = groupModels(models.filter((m) => m.chat))
      .sort((a, b) => (b.health?.ok ? 1 : 0) - (a.health?.ok ? 1 : 0) || (b.rating?.share ?? -1) - (a.rating?.share ?? -1));
    let saved = "";
    try { saved = localStorage.getItem("studio-code-model") || ""; } catch { /* storage blocked */ }
    $("code-model").innerHTML = groups.map((g) => {
      const id = bestRoute(g).id, tier = g.rating?.tier ? ` (Tier ${g.rating.tier})` : "";
      return `<option value="${esc(id)}">${esc(g.name)}${tier}${g.health?.ok ? "" : " (gangguan)"}</option>`;
    }).join("");
    const ids = [...$("code-model").options].map((o) => o.value);
    $("code-model").value = ids.includes(saved) ? saved : ids.find((id) => PREFERRED_MODEL.test(id)) || ids[0] || "";
  } catch (err) {
    status(`Daftar model teks gagal dimuat: ${err.message}`, true);
  }
}
$("code-model").addEventListener("change", () => { try { localStorage.setItem("studio-code-model", $("code-model").value); } catch { /* ignore */ } });

// ---- mode, output and tab switches ----------------------------------------------
function setStudioMode(mode) {
  state.mode = mode;
  body.dataset.studio = mode;
  document.querySelectorAll("[data-studio-mode]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.studioMode === mode)));
  $("revise-note").textContent = mode === "code"
    ? "Kode terakhir dan instruksimu dikirim ke model supaya kodenya ditambal, bukan dibuat ulang. Area Lasso/Kotak ikut dikirim sebagai koordinat. Coretan manual di kanvas tidak ikut."
    : "Gambar di kanvas saat ini (termasuk coretan dan teksmu) dikirim sebagai acuan. Pilih area dengan Lasso atau Kotak supaya hanya bagian itu yang diubah.";
  try { localStorage.setItem("studio-mode", mode); } catch { /* ignore */ }
  setTab("preview");
  syncButtons();
}

function setOutput(output) {
  code.output = output;
  body.dataset.output = output;
  document.querySelectorAll("[data-output-pick]").forEach((b) => b.setAttribute("aria-checked", String(b.dataset.outputPick === output)));
  const keep = $("code-preset").value;
  $("code-preset").innerHTML = Object.entries(PRESETS[output])
    .map(([v, label]) => `<option value="${v}" title="${v.replace("x", "×")}${output === "video" ? `, ${FPS} fps` : ""}">${label}</option>`).join("");
  if (PRESETS[output][keep]) $("code-preset").value = keep;
  presetNote();
  $("code-submit").textContent = output === "video" ? "Buat video" : "Buat gambar";
  if (output === "image") pause();
  setTab(code.tab);
}

function presetNote() {
  $("preset-note").textContent = `${$("code-preset").value.replace("x", " × ")} px${code.output === "video" ? `, ${FPS} fps` : ""}`;
}
$("code-preset").addEventListener("change", presetNote);

function setTab(tab) {
  code.tab = state.mode === "code" ? tab : "preview";
  body.dataset.view = code.tab;
  document.querySelectorAll("[data-tab]").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === code.tab)));
  if (code.tab === "preview" && hasImage()) requestAnimationFrame(fit);
}

document.querySelectorAll("[data-studio-mode]").forEach((b) => b.addEventListener("click", () => setStudioMode(b.dataset.studioMode)));
document.querySelectorAll("[data-output-pick]").forEach((b) => b.addEventListener("click", () => setOutput(b.dataset.outputPick)));
document.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () => setTab(b.dataset.tab)));

// ---- talking to the model (the hub's /api/chat stream) ---------------------------------
async function streamCode(messages, onText) {
  code.controller = new AbortController();
  const res = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, signal: code.controller.signal,
    body: JSON.stringify({ model: $("code-model").value, temperature: 0.6, max_tokens: 8192, mode: "public", messages }) });
  if (!res.ok) {
    const info = await res.json().catch(() => ({}));
    throw new Error(info.error || `HTTP ${res.status}`);
  }
  const reader = res.body.getReader(), dec = new TextDecoder();
  let buf = "", text = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const lines = buf.split("\n");
    buf = lines.pop();
    for (const line of lines) {
      const data = line.startsWith("data:") ? line.slice(5).trim() : "";
      if (!data || data === "[DONE]") continue;
      let chunk;
      try { chunk = JSON.parse(data); } catch { continue; }
      if (chunk.error) throw new Error(chunk.error.message || JSON.stringify(chunk.error));
      const delta = chunk.choices?.[0]?.delta || {};
      if (delta.content) { text += delta.content; onText(text, false); }
      else if (delta.reasoning_content || delta.reasoning) onText(text, true);
    }
  }
  return text;
}

// the code inside the reply: the longest fenced block, an unterminated fence, or the whole text
function extractCode(text) {
  const blocks = [...text.matchAll(/```([\w-]*)[^\n]*\n([\s\S]*?)```/g)].sort((a, b) => b[2].length - a[2].length);
  const open = text.match(/```([\w-]*)[^\n]*\n([\s\S]*)$/);
  const [lang, src] = blocks[0] ? [blocks[0][1], blocks[0][2]] : open ? [open[1], open[2]] : ["", text];
  const clean = src.trim();
  const svg = /^(svg|xml)$/i.test(lang) || /^(<\?xml[^>]*>\s*)?(<!--[\s\S]*?-->\s*)*<svg[\s>]/i.test(clean);
  return { lang: svg ? "svg" : "js", src: clean };
}

// ---- sandboxed runner -----------------------------------------------------------
function runnerDoc(kind, src, w, h, d) {
  const safe = src.replace(/<\/script/gi, "<\\/script").replace(/<!--/g, "<\\!--");
  return `<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'">
<style>html,body{margin:0;height:100%;background:#000;overflow:hidden}canvas{display:block;width:100%;height:100%;object-fit:contain}</style>
<canvas width="${w}" height="${h}"></canvas>
<script>
const W = ${w}, H = ${h}, D = ${d}, KIND = "${kind}", FPS = ${FPS};
const canvas = document.querySelector("canvas"), ctx = canvas.getContext("2d");
const post = (m) => parent.postMessage(m, "*");
let failed = false;
const fail = (e) => { if (failed) return; failed = true; post({ type: "error", message: String(e && e.message ? e.message : e) }); };
addEventListener("error", (e) => fail(e.error || e.message));
addEventListener("unhandledrejection", (e) => fail(e.reason));
</script>
<script>${safe}</script>
<script>
(async () => {
  if (failed) return;
  try {
    if (KIND === "image") {
      if (typeof draw !== "function") throw new Error("kode tidak mendefinisikan draw(ctx, width, height)");
      await draw(ctx, W, H);
      return post({ type: "image", url: canvas.toDataURL("image/png") });
    }
    if (typeof renderFrame !== "function") throw new Error("kode tidak mendefinisikan renderFrame(ctx, t, duration, width, height)");
    const frame = (t) => { ctx.save(); ctx.setTransform(1, 0, 0, 1, 0, 0); renderFrame(ctx, t, D, W, H); ctx.restore(); };
    frame(D * 0.35);
    const poster = canvas.toDataURL("image/jpeg", 0.85);
    frame(D); frame(0);
    let playing = false, start = 0, offset = 0, t = 0, raf = 0, rec = null;
    const loop = (now) => {
      if (failed) return;
      t = offset + (now - start) / 1000;
      if (t >= D) {
        if (rec) { frame(D); rec.stop(); return; }
        start = now; offset = 0; t = 0;
      }
      try { frame(t); } catch (e) { playing = false; return fail(e); }
      post({ type: "time", t, recording: Boolean(rec) });
      raf = requestAnimationFrame(loop);
    };
    const play = () => { if (playing) return; playing = true; start = performance.now(); offset = t; raf = requestAnimationFrame(loop); };
    const pause = () => { playing = false; cancelAnimationFrame(raf); };
    addEventListener("message", (e) => {
      const m = e.data || {};
      if (rec && m.type !== "cancel") return;
      if (m.type === "play") play();
      else if (m.type === "pause") pause();
      else if (m.type === "seek") { t = Math.max(0, Math.min(D, m.t)); offset = t; start = performance.now(); try { frame(t); } catch (err) { fail(err); } post({ type: "time", t }); }
      else if (m.type === "export") {
        pause();
        const mime = ["video/mp4;codecs=avc1.42E01F", "video/mp4", "video/webm;codecs=vp9", "video/webm"].find((x) => MediaRecorder.isTypeSupported(x));
        const chunks = [];
        rec = new MediaRecorder(canvas.captureStream(FPS), { mimeType: mime, videoBitsPerSecond: 8000000 });
        rec.ondataavailable = (ev) => ev.data.size && chunks.push(ev.data);
        rec.onstop = () => { const type = mime.split(";")[0]; rec = null; playing = false; t = 0; frame(0); post({ type: "video", blob: new Blob(chunks, { type }), mime: type }); };
        frame(0); t = 0; rec.start(250); playing = true; start = performance.now(); offset = 0; raf = requestAnimationFrame(loop);
      } else if (m.type === "cancel" && rec) { rec.onstop = null; rec.stop(); rec = null; pause(); post({ type: "cancelled" }); }
    });
    post({ type: "ready", poster });
  } catch (e) { fail(e); }
})();
</script>`;
}

// run code in a fresh sandboxed iframe; resolves with the runner's first "image" or "ready" message
function runSandbox(kind, src, w, h, d, frame) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => done(reject, new Error(`kode tidak selesai dalam ${RENDER_TIMEOUT / 1000} detik`)), RENDER_TIMEOUT);
    const onMessage = (e) => {
      if (e.source !== frame.contentWindow) return;
      const m = e.data || {};
      if (m.type === "error") done(reject, new Error(m.message));
      else if (m.type === "image" || m.type === "ready") done(resolve, m);
    };
    function done(fn, value) { clearTimeout(timer); removeEventListener("message", onMessage); fn(value); }
    addEventListener("message", onMessage);
    frame.srcdoc = runnerDoc(kind, src, w, h, d);
  });
}

async function svgCanvas(src, w, h) {
  if (/<foreignObject/i.test(src)) throw new Error("SVG memakai <foreignObject>, yang tidak bisa digambar ke kanvas");
  const doc = new DOMParser().parseFromString(src, "image/svg+xml");
  const bad = doc.querySelector("parsererror");
  if (bad) throw new Error(`SVG tidak valid: ${bad.textContent.trim().slice(0, 200)}`);
  const root = doc.documentElement;
  if (root.localName !== "svg") throw new Error("hasilnya bukan elemen <svg>");
  root.querySelectorAll("script").forEach((s) => s.remove());
  if (!root.getAttribute("viewBox")) root.setAttribute("viewBox", `0 0 ${root.getAttribute("width") || w} ${root.getAttribute("height") || h}`);
  root.setAttribute("width", w); root.setAttribute("height", h);
  const url = URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(root)], { type: "image/svg+xml" }));
  try {
    const img = await loadImage(url);
    const c = document.createElement("canvas");
    c.width = w; c.height = h;
    c.getContext("2d").drawImage(img, 0, 0, w, h);
    return c;
  } finally {
    URL.revokeObjectURL(url);
  }
}

function presetSize() {
  const [w, h] = $("code-preset").value.split("x").map(Number);
  return { w, h, d: +$("code-duration").value };
}

// render the current code; images go onto the studio canvas, videos into the player
async function render(lang, src) {
  const { w, h, d } = presetSize();
  if (code.output === "video") {
    if (lang !== "js") throw new Error("video harus berupa JavaScript dengan renderFrame()");
    pause();
    // a fresh frame, laid out before it loads: a runner loaded while the player was hidden never gets a size in Chrome
    const frame = $("runner").cloneNode(false);
    $("runner").replaceWith(frame);
    await new Promise(requestAnimationFrame);
    const ready = await runSandbox("video", src, w, h, d, frame);
    code.duration = d;
    $("screen").style.aspectRatio = `${w} / ${h}`;
    $("player-empty").hidden = true;
    seekUi(0);
    return dataBlob(ready.poster);
  }
  let picture;
  if (lang === "svg") picture = await svgCanvas(src, w, h);
  else {
    if (!code.runner) {
      code.runner = Object.assign(document.createElement("iframe"), { title: "runner", hidden: true });
      code.runner.setAttribute("sandbox", "allow-scripts");
      document.body.append(code.runner);
    }
    picture = await loadImage((await runSandbox("image", src, w, h, d, code.runner)).url);
  }
  show(picture);
  return null;
}

function dataBlob(url) {
  const [head, b64] = url.split(",");
  const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
  return new Blob([bytes], { type: head.slice(5, head.indexOf(";")) });
}

// ---- generate / revise with one automatic repair round ------------------------------
async function generate(messages, prompt) {
  busy("Model sedang menulis kode");
  $("busy-cancel").hidden = false;
  status("");
  const started = performance.now();
  try {
    let convo = messages;
    for (let attempt = 0; ; attempt += 1) {
      const reply = await streamCode(convo, (text, thinking) => {
        const lines = text.split("\n").length;
        $("busy-text").textContent = thinking && !text ? "Model sedang berpikir" : `${attempt ? "Memperbaiki" : "Menulis"} kode, ${lines} baris`;
        streamSource(text);
      });
      const { lang, src } = extractCode(reply);
      setSource({ lang, src });
      try {
        $("busy-text").textContent = "Menjalankan kode";
        const poster = await render(lang, src);
        state.code = { output: code.output, lang, src, prompt, model: $("code-model").value, system: convo[0].content };
        syncButtons();
        setTab("preview");
        const secs = ((performance.now() - started) / 1000).toFixed(0);
        status(`${code.output === "video" ? "Video" : "Gambar"} dari kode selesai dalam ${secs} dtk${attempt ? " (diperbaiki otomatis sekali)" : ""}.`);
        await saveHistory({ prompt, model: $("code-model").value, kind: "code", output: code.output, lang, code: src,
          preset: $("code-preset").value, duration: +$("code-duration").value }, poster);
        return;
      } catch (err) {
        if (attempt) throw new Error(`kode masih gagal setelah diperbaiki: ${err.message}`);
        convo = [...convo, { role: "assistant", content: fence(lang, src) },
          { role: "user", content: `Running that code failed with this error:\n${err.message}\nFix it and reply with the complete corrected code in one fenced block.` }];
      }
    }
  } catch (err) {
    status(err.name === "AbortError" ? "Dibatalkan." : `Gagal: ${err.message}`, err.name !== "AbortError");
    setTab("code");
  } finally {
    code.controller = null;
    $("busy-cancel").hidden = true;
    busy("");
  }
}

const fence = (lang, src) => `\`\`\`${lang}\n${src}\n\`\`\``;

$("code-gen").addEventListener("submit", (e) => {
  e.preventDefault();
  const { w, h, d } = presetSize(), prompt = $("code-prompt").value.trim();
  generate([{ role: "system", content: systemPrompt(code.output, w, h, d) }, { role: "user", content: prompt }], prompt);
});

// called by the shared revise form while Code Studio is active
function reviseCode(instruction) {
  const prev = state.code;
  if (!prev) return status("Buat gambar atau video dengan kode dulu.", true);
  let note = "";
  if (state.sel && prev.output === "image") {
    const b = bounds(state.sel);
    note = `\nApply the change only to the area x=${Math.round(b.x)}, y=${Math.round(b.y)}, width=${Math.round(b.w)}, `
      + `height=${Math.round(b.h)} (pixels of the ${view.width}x${view.height} output) and leave the rest as it is.`;
  }
  setOutput(prev.output);
  const { w, h, d } = presetSize();
  generate([{ role: "system", content: systemPrompt(prev.output, w, h, d) }, { role: "user", content: prev.prompt },
    { role: "assistant", content: fence(prev.lang, prev.src) },
    { role: "user", content: `Revise the code: ${instruction}${note}\nKeep everything the instruction does not ask to change `
      + "and reply with the complete updated code in one fenced block." }], prev.prompt);
}

$("busy-cancel").addEventListener("click", () => code.controller?.abort());

// ---- code viewer: highlighted overlay under an editable textarea --------------------------
const TOKENS = {
  js: /(\/\/[^\n]*|\/\*[\s\S]*?\*\/)|("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)|\b(\d+(?:\.\d+)?(?:e[+-]?\d+)?)\b|\b(const|let|var|function|return|if|else|for|while|of|in|new|class|async|await|break|continue|switch|case|default|true|false|null|undefined|this|typeof|Math)\b/g,
  svg: /(<!--[\s\S]*?-->)|("[^"]*"|'[^']*')|\b(\d+(?:\.\d+)?)\b|(<\/?[\w:-]+|\/?>)/g,
};

function highlight(src, lang) {
  let out = "", last = 0;
  for (const m of src.matchAll(TOKENS[lang])) {
    const kind = ["c", "s", "n", "k"][m.slice(1).findIndex((g) => g !== undefined)];
    out += esc(src.slice(last, m.index)) + `<span class="t-${kind}">${esc(m[0])}</span>`;
    last = m.index + m[0].length;
  }
  return out + esc(src.slice(last)) + "\n";
}

function paintCode() {
  const src = $("code-src").value;
  $("code-hl").innerHTML = highlight(src, code.lang || "js");
  $("code-lang").textContent = code.lang === "svg" ? "SVG" : "JavaScript";
  $("code-meta").textContent = `${src ? src.split("\n").length : 0} baris`;
}

let pendingText = null;
function streamSource(text) {  // repaint the viewer at most once per frame while the reply streams in
  if (pendingText === null) requestAnimationFrame(() => { setSource(extractCode(pendingText)); pendingText = null; });
  pendingText = text;
}

function setSource({ lang, src }) {
  code.lang = lang;
  $("code-src").value = src;
  paintCode();
}

$("code-src").addEventListener("input", () => { code.lang = extractCode($("code-src").value).lang; paintCode(); });
$("code-src").addEventListener("scroll", () => {
  $("code-hl").parentElement.scrollTop = $("code-src").scrollTop;
  $("code-hl").parentElement.scrollLeft = $("code-src").scrollLeft;
});

$("code-copy").addEventListener("click", async () => {
  const src = $("code-src").value;
  try { await navigator.clipboard.writeText(src); } catch {
    $("code-src").select();
    document.execCommand("copy");
  }
  $("code-copy").textContent = "Tersalin";
  setTimeout(() => { $("code-copy").textContent = "Salin"; }, 1400);
});

// re-run hand-edited code without asking the model
$("code-run").addEventListener("click", async () => {
  const { lang, src } = { lang: code.lang, src: $("code-src").value };
  busy("Menjalankan kode");
  try {
    const poster = await render(lang, src);
    state.code = { ...(state.code || { prompt: $("code-prompt").value.trim(), model: $("code-model").value }), output: code.output, lang, src };
    syncButtons();
    setTab("preview");
    status("Kode dijalankan ulang.");
    await saveHistory({ prompt: state.code.prompt || "kode manual", model: "manual", kind: "code", output: code.output, lang, code: src,
      preset: $("code-preset").value, duration: +$("code-duration").value }, poster);
  } catch (err) {
    status(`Kode gagal dijalankan: ${err.message}`, true);
  } finally {
    busy("");
  }
});

// ---- video player ---------------------------------------------------------------
function post(message) { $("runner").contentWindow?.postMessage(message, "*"); }
function play() { if (!code.duration || code.recording) return; code.playing = true; $("play").textContent = "Jeda"; post({ type: "play" }); }
function pause() { code.playing = false; $("play").textContent = "Putar"; post({ type: "pause" }); }

function seekUi(t) {
  code.t = t;
  $("scrub").value = code.duration ? Math.round((t / code.duration) * 1000) : 0;
  $("clock").textContent = `${t.toFixed(1)} / ${(code.duration || 0).toFixed(1)} dtk`;
}

addEventListener("message", (e) => {
  if (e.source !== $("runner").contentWindow) return;
  const m = e.data || {};
  if (m.type === "time") {
    seekUi(m.t);
    if (m.recording) $("export-video").textContent = `Merekam ${Math.round((m.t / code.duration) * 100)}%`;
  } else if (m.type === "error" && state.code && $("busy").hidden) {
    pause();
    status(`Animasi error saat diputar: ${m.message}`, true);
  } else if (m.type === "video" || m.type === "cancelled") {
    code.recording = false;
    $("export-video").textContent = "Unduh MP4 / WebM";
    seekUi(0);
    if (m.type === "video") {
      const a = Object.assign(document.createElement("a"), { href: URL.createObjectURL(m.blob),
        download: `arka-${Date.now()}.${m.mime.includes("mp4") ? "mp4" : "webm"}` });
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 2000);
      status(`Video diunduh sebagai ${m.mime.includes("mp4") ? "MP4" : "WebM"}.`);
    }
  }
});

$("play").addEventListener("click", () => (code.playing ? pause() : play()));
$("scrub").addEventListener("input", () => {
  if (!code.duration) return;
  const t = (+$("scrub").value / 1000) * code.duration;
  seekUi(t);
  post({ type: "seek", t });
});
document.querySelectorAll("[data-step]").forEach((b) => b.addEventListener("click", () => {
  if (!code.duration) return;
  pause();
  const t = Math.max(0, Math.min(code.duration, code.t + +b.dataset.step / FPS));
  seekUi(t);
  post({ type: "seek", t });
}));
$("export-video").addEventListener("click", () => {
  if (!code.duration) return;
  if (code.recording) return post({ type: "cancel" });
  code.recording = true;
  code.playing = false;
  $("play").textContent = "Putar";
  status(`Merekam ${code.duration} detik video di browser, biarkan tab ini terbuka.`);
  post({ type: "export" });
});

// ---- history items made with code ------------------------------------------------
async function openCodeItem(item) {
  setStudioMode("code");
  setOutput(item.output || "image");
  if (item.preset && PRESETS[code.output][item.preset]) $("code-preset").value = item.preset;
  presetNote();
  if (item.duration) $("code-duration").value = String(item.duration);
  $("code-prompt").value = item.prompt;
  setSource({ lang: item.lang, src: item.code });
  state.code = { output: code.output, lang: item.lang, src: item.code, prompt: item.prompt, model: item.model };
  state.historyId = item.id;
  try {
    if (code.output === "video") await render(item.lang, item.code);
    else {
      const url = URL.createObjectURL(item.blob);
      try { show(await loadImage(url)); } finally { URL.revokeObjectURL(url); }
    }
  } catch (err) {
    status(`Riwayat gagal dibuka: ${err.message}`, true);
  }
  syncButtons();
  renderHistory();
}

// ---- boot -----------------------------------------------------------------
setOutput("image");
let startMode = "native";
try { startMode = localStorage.getItem("studio-mode") === "code" ? "code" : "native"; } catch { /* ignore */ }
setStudioMode(startMode);
fillCodeModels();
