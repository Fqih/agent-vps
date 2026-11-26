// Sandbox: try any chat model through the hub. Conversation lives in this tab only.
const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const PRESETS = {
  ringkas: "Jawab singkat dan langsung ke inti. Maksimal lima kalimat kecuali diminta lebih.",
  coding: "Kamu senior software engineer. Beri kode yang bisa langsung dijalankan, penjelasan singkat, tanpa basa-basi.",
  json: "Balas hanya dengan JSON valid, tanpa teks lain dan tanpa code fence.",
};
const COPY_ICON = svg('<rect x="9" y="9" width="11" height="11" rx="2.5"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/>');
let all = [], models = [], groups = [], model = null, turns = [], controller = null, chatUrl = "", effort = "auto";
let mode = params.get("mode") === "sensitive" ? "sensitive" : getMode();

// ---- small markdown renderer: everything is escaped first, then a few safe patterns become tags ----
function inline(t) {
  return t.replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<em>$2</em>")
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
}

function prose(text) {
  const out = [];
  let list = null;
  const close = () => { if (list) { out.push(`</${list}>`); list = null; } };
  for (const raw of esc(text).split("\n")) {
    const line = raw.trimEnd();
    const h = line.match(/^(#{1,4})\s+(.*)/), ul = line.match(/^\s*[-*]\s+(.*)/), ol = line.match(/^\s*\d+[.)]\s+(.*)/);
    if (ul || ol) {
      const tag = ul ? "ul" : "ol";
      if (list !== tag) { close(); out.push(`<${tag}>`); list = tag; }
      out.push(`<li>${inline((ul || ol)[1])}</li>`);
      continue;
    }
    close();
    if (h) out.push(`<h${h[1].length + 2}>${inline(h[2])}</h${h[1].length + 2}>`);
    else if (line.trim()) out.push(`<p>${inline(line)}</p>`);
  }
  close();
  return out.join("");
}

function md(src) {
  // odd chunks sit between ``` fences; an unclosed fence while streaming still renders as code
  return src.split("```").map((chunk, i) => {
    if (i % 2 === 0) return prose(chunk);
    const nl = chunk.indexOf("\n"), lang = nl > 0 ? chunk.slice(0, nl).trim() : "";
    const code = nl >= 0 ? chunk.slice(nl + 1) : chunk;
    return `<div class="code"><div class="code-head"><span>${esc(lang || "kode")}</span>
      <button type="button" data-copycode>Salin</button></div><pre><code>${esc(code.replace(/\n$/, ""))}</code></pre></div>`;
  }).join("");
}

// ---- clipboard (plain http on the tailnet has no clipboard API, so fall back to execCommand) ----
async function copyText(text, btn) {
  try { await navigator.clipboard.writeText(text); } catch {
    const t = Object.assign(document.createElement("textarea"), { value: text });
    document.body.append(t); t.select(); document.execCommand("copy"); t.remove();
  }
  if (!btn) return;
  btn.classList.add("done");
  setTimeout(() => btn.classList.remove("done"), 1200);
}

// ---- inspector ---------------------------------------------------------------
function groupOf(m) { return groups.find((g) => g.key === routeKey(m.id)); }

function showModel(m) {
  model = m;
  const g = groupOf(m);
  document.title = `${g.name} · Sandbox`;
  $("title").textContent = g.name;
  $("canvas-title").innerHTML = `${vendorMark(g)}<span>${esc(g.name)}</span><span class="via">${esc(m.provider_label)}</span>`;
  $("picker-mark").innerHTML = vendorMark(g);
  $("picker-name").textContent = g.name;
  $("hello-mark").innerHTML = vendorMark(g);
  document.querySelector(".bench").style.setProperty("--glow", glowOf(g));
  if (effort !== "auto" && !m.thinking_levels.includes(effort)) effort = "auto";
  renderSpec(m, g);
  renderRoutes(g);
  $("caps-hint").innerHTML = ["vision", "pdf", "tools", "search"].filter((k) => m.caps.includes(k))
    .map((k) => `<span title="Model ini mendukung ${CAPS[k].label}">${CAPS[k].icon}</span>`).join("");
  portalLink();
}

function renderSpec(m, g) {
  const caps = m.caps.map((k) => CAPS[k] ? `<li>${CAPS[k].icon}${CAPS[k].label}</li>` : `<li>${esc(k === "videoInput" ? "Video" : k)}</li>`).join("");
  const levels = m.thinking_levels.length ? `<div class="spec-row"><span class="label">Thinking</span>
    <div class="effort" role="radiogroup" aria-label="Tingkat thinking">${["auto", ...m.thinking_levels].map((l) =>
      `<button type="button" role="radio" data-effort="${esc(l)}" aria-checked="${l === effort}">${esc(l)}</button>`).join("")}</div></div>` : "";
  $("spec").innerHTML = `<div class="spec-head"><b>${esc(g.name)}</b>${g.rating ? gradeBadge(g.rating) : ""}</div>
    <button class="id-pill" type="button" data-copy="${esc(m.id)}" title="Salin model ID">${COPY_ICON}<span>${esc(m.id)}</span></button>
    <div class="stats"><div><span>Konteks</span><b>${fmtTokens(m.context)}</b></div><div><span>Max output</span><b>${fmtTokens(m.max_output)}</b></div></div>
    ${caps ? `<ul class="tags">${caps}</ul>` : '<p class="muted">Belum ada data kemampuan.</p>'}
    ${levels}
    <p class="banner ${m.sensitive ? "safe" : "warn"}">${m.sensitive
      ? "Provider ini ada di daftar aman, boleh untuk data sensitif."
      : "Prompt yang berisi data rahasia akan ditahan sebelum dikirim."}</p>`;
}

function renderRoutes(g) {
  $("routes-wrap").hidden = g.routes.length < 2;
  $("routes").innerHTML = g.routes.map((r) => {
    const state = r.health ? (r.health.ok ? `${(r.health.ms / 1000).toFixed(1)} dtk` : failReason(r.health).label) : "";
    const cls = r.health ? (r.health.ok ? speedClass(r.health.ms) : "down") : "";
    return `<button type="button" role="radio" data-route="${esc(r.id)}" aria-checked="${r.id === model.id}">
      <span>${esc(r.provider_label)}</span>${r.sensitive ? '<i class="nda">NDA</i>' : ""}${state ? `<small class="${cls}">${esc(state)}</small>` : ""}</button>`;
  }).join("");
}

// "Buka di portal" carries the model and the last prompt, so the portal chat starts where the sandbox left off
function portalLink() {
  const base = portalBase(chatUrl);
  if (!base || !model) return;
  const last = [...turns].reverse().find((t) => t.role === "user");
  const q = last ? `&q=${encodeURIComponent(last.content.slice(0, 2000))}` : "";
  Object.assign($("portal"), { href: `${base}/?model=${encodeURIComponent(model.id)}${q}`, hidden: false });
}

// ---- model picker --------------------------------------------------------------
function renderPicker() {
  const q = $("picker-q").value.trim().toLowerCase();
  const shown = groups.filter((g) => !q || `${g.name} ${g.key}`.toLowerCase().includes(q));
  $("picker-list").innerHTML = shown.length ? shown.map((g) => `<li role="option" data-key="${esc(g.key)}" aria-selected="${model && g.key === routeKey(model.id)}">
      ${vendorMark(g)}<span class="opt-name" title="${esc(g.name)}">${esc(g.name)}</span>
      ${g.routes.length > 1 ? `<small>${g.routes.length} jalur</small>` : ""}${g.rating ? `<span class="opt-tier tier-${g.rating.tier}">${g.rating.tier}</span>` : ""}</li>`).join("")
    : '<li class="none">Tidak ada model yang cocok</li>';
}

function openPicker(open) {
  $("picker-pop").hidden = !open;
  $("picker-btn").setAttribute("aria-expanded", String(open));
  if (!open) return;
  $("picker-q").value = "";
  renderPicker();
  $("picker-q").focus();
  $("picker-list").querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "center" });
}

function choose(key) {
  openPicker(false);
  const g = groups.find((x) => x.key === key);
  if (g) fillModels(bestRoute(g).id);
  $("picker-btn").focus();
}

$("picker-btn").addEventListener("click", () => { if (!controller) openPicker($("picker-pop").hidden); });
$("picker-q").addEventListener("input", renderPicker);
$("picker-list").addEventListener("click", (e) => { const li = e.target.closest("[data-key]"); if (li) choose(li.dataset.key); });
$("picker-q").addEventListener("keydown", (e) => {
  const items = [...$("picker-list").querySelectorAll("[data-key]")];
  let i = items.findIndex((li) => li.classList.contains("active"));
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    items[i]?.classList.remove("active");
    i = Math.max(0, Math.min(items.length - 1, i + (e.key === "ArrowDown" ? 1 : -1)));
    items[i]?.classList.add("active");
    items[i]?.scrollIntoView({ block: "nearest" });
  } else if (e.key === "Enter") {
    e.preventDefault();
    choose((items[i] || items[0])?.dataset.key);
  } else if (e.key === "Escape") {
    openPicker(false);
    $("picker-btn").focus();
  }
});
document.addEventListener("click", (e) => { if (!e.target.closest("#picker")) openPicker(false); });

$("routes").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-route]");
  if (btn && !controller) fillModels(btn.dataset.route);
});
$("spec").addEventListener("click", (e) => {
  const copy = e.target.closest("[data-copy]"), lvl = e.target.closest("[data-effort]");
  if (copy) copyText(copy.dataset.copy, copy);
  if (lvl) {
    effort = lvl.dataset.effort;
    $("spec").querySelectorAll("[data-effort]").forEach((b) => b.setAttribute("aria-checked", String(b === lvl)));
  }
});
$("presets").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-preset]");
  if (btn) $("system").value = PRESETS[btn.dataset.preset];
});
[["temp", (v) => (+v).toFixed(1)], ["maxtok", (v) => (+v).toLocaleString("id-ID")]].forEach(([id, fmt]) => {
  const sync = () => { $(`${id}-out`).value = fmt($(id).value); };
  $(id).addEventListener("input", sync);
  sync();
});

// ---- conversation ----------------------------------------------------------------
function hasMessages() { return Boolean($("log").querySelector(".msg")); }

function bubble(role, text) {
  $("intro").hidden = true;
  $("clear").hidden = false;
  const el = document.createElement("div");
  el.className = `msg ${role}`;
  if (role === "user") el.textContent = text;
  else el.innerHTML = `<span class="bot-mark">${vendorMark(groupOf(model))}</span><div class="bot-body">
    <details class="think" hidden><summary>Proses berpikir</summary><div class="think-text"></div></details>
    <div class="text md"><span class="typing" aria-label="Menunggu jawaban"><i></i><i></i><i></i></span></div>
    <footer class="msg-foot" hidden><span class="tele"></span><span class="acts">
      <button type="button" data-act="copy">${COPY_ICON}Salin</button>
      <button type="button" data-act="regen">${svg('<path d="M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7"/>')}Ulangi</button></span></footer></div>`;
  $("log").append(el);
  el.scrollIntoView({ block: "end" });
  return el;
}

function busy(on) {
  $("send").hidden = on;
  $("stop").hidden = !on;
  $("picker-btn").disabled = on;
}

function secretsBox(el, text, err) {
  el.querySelector(".text").innerHTML = `<div class="error-box">Ditahan: ${esc(err.message)}.
    Hapus datanya, ganti ke mode Sensitif, atau kirim tetap kalau kamu yakin.
    <div style="margin-top:8px"><button class="btn quiet" type="button">Kirim tetap lewat ${esc(model.provider_label)}</button></div></div>`;
  el.querySelector(".error-box button").addEventListener("click", () => {
    el.previousElementSibling?.remove();
    el.remove();
    send(text, true);
  });
}

function badge(label, value) { return `<span class="tb"><span>${label}</span>${value}</span>`; }

async function send(text, allowSecrets = false) {
  turns.push({ role: "user", content: text });
  portalLink();
  bubble("user", text);
  const el = bubble("bot");
  const out = el.querySelector(".text"), think = el.querySelector(".think"), foot = el.querySelector(".msg-foot");
  const system = $("system").value.trim();
  const body = { model: model.id, temperature: +$("temp").value, max_tokens: +$("maxtok").value, mode,
    allow_secrets: allowSecrets, messages: [...(system ? [{ role: "system", content: system }] : []), ...turns],
    ...(effort !== "auto" ? { reasoning_effort: effort } : {}) };
  controller = new AbortController();
  busy(true);
  const start = performance.now();
  let first = 0, answer = "", usage = null, frame = 0;
  const paint = () => { frame = 0; out.innerHTML = md(answer); };
  try {
    const res = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body), signal: controller.signal });
    if (!res.ok) {
      const info = await res.json().catch(() => ({}));
      throw Object.assign(new Error(info.error || `HTTP ${res.status}`), { secrets: res.status === 422 });
    }
    const reader = res.body.getReader(), dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split("\n");
      buf = lines.pop();
      for (const line of lines) {
        if (!line.startsWith("data:")) continue;
        const data = line.slice(5).trim();
        if (data === "[DONE]") continue;
        let chunk;
        try { chunk = JSON.parse(data); } catch { continue; }
        if (chunk.error) throw new Error(chunk.error.message || JSON.stringify(chunk.error));
        if (chunk.usage) usage = chunk.usage;
        const delta = chunk.choices?.[0]?.delta || {};
        const reasoning = delta.reasoning_content || delta.reasoning;
        if (reasoning) { think.hidden = false; think.querySelector(".think-text").textContent += reasoning; }
        if (delta.content) {
          if (!first) first = performance.now();
          answer += delta.content;
          frame ||= requestAnimationFrame(paint);  // re-render markdown at most once per frame
        }
      }
      el.scrollIntoView({ block: "end" });
    }
    if (frame) cancelAnimationFrame(frame);
    paint();
    if (!answer) out.innerHTML = '<p class="muted">Model tidak mengirim teks.</p>';
    const secs = (performance.now() - start) / 1000, n = (v) => (v ?? "?").toLocaleString("en-US");
    foot.querySelector(".tele").innerHTML = [first ? badge("TTFT", `${((first - start) / 1000).toFixed(1)}s`) : "",
      badge("Total", `${secs.toFixed(1)}s`), usage ? badge("Token", `${n(usage.prompt_tokens)} in / ${n(usage.completion_tokens)} out`) : ""].join("");
    foot.hidden = false;
  } catch (err) {
    if (err.name === "AbortError") {
      paint();
      foot.querySelector(".tele").innerHTML = badge("Status", "dihentikan");
      foot.hidden = false;
    } else if (err.secrets) secretsBox(el, text, err);
    else out.innerHTML = `<div class="error-box">Model tidak menjawab: ${esc(err.message)}</div>`;
  } finally {
    if (answer) turns.push({ role: "assistant", content: answer });
    else turns.pop();
    el.dataset.answer = answer;
    controller = null;
    busy(false);
    $("prompt").focus();
  }
}

// regenerate the last answer: drop it and its question, then ask the same question again
function regenerate(el) {
  if (controller || el !== [...$("log").querySelectorAll(".msg.bot")].at(-1)) return;
  const user = el.previousElementSibling;
  const text = user?.textContent || "";
  if (!text) return;
  if (turns.at(-1)?.role === "assistant") turns.pop();
  if (turns.at(-1)?.role === "user") turns.pop();
  user.remove();
  el.remove();
  send(text);
}

$("log").addEventListener("click", (e) => {
  const code = e.target.closest("[data-copycode]"), act = e.target.closest("[data-act]");
  if (code) return copyText(code.closest(".code").querySelector("code").textContent, code);
  if (!act) return;
  const el = act.closest(".msg");
  if (act.dataset.act === "copy") copyText(el.dataset.answer || "", act);
  else regenerate(el);
});
$("starters").addEventListener("click", (e) => {
  const btn = e.target.closest("button");
  if (!btn || !model || controller) return;
  $("prompt").value = btn.textContent;
  $("composer").requestSubmit();
});

$("composer").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("prompt").value.trim();
  if (!text || !model || controller) return;
  $("prompt").value = "";
  $("prompt").style.height = "";
  send(text);
});
$("prompt").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("composer").requestSubmit(); }
});
$("prompt").addEventListener("input", (e) => { e.target.style.height = ""; e.target.style.height = `${Math.min(e.target.scrollHeight, 240)}px`; });
$("stop").addEventListener("click", () => controller?.abort());
$("clear").addEventListener("click", () => {
  controller?.abort();
  turns = [];
  portalLink();
  $("log").querySelectorAll(".msg").forEach((n) => n.remove());
  $("intro").hidden = false;
  $("clear").hidden = true;
});

// ---- model list, mode and url ------------------------------------------------------
function syncUrl() {
  history.replaceState(null, "", `/try?model=${encodeURIComponent(model.id)}${mode === "sensitive" ? "&mode=sensitive" : ""}`);
}

function fillModels(wantedId) {
  models = all.filter((m) => mode !== "sensitive" || m.sensitive);
  groups = groupModels(models).sort((a, b) => (b.rating?.share ?? -1) - (a.rating?.share ?? -1) || a.name.localeCompare(b.name));
  const byKey = (k) => groups.find((g) => g.key === k);
  const wanted = models.find((m) => m.id === wantedId)
    || (byKey(routeKey(wantedId || "")) && bestRoute(byKey(routeKey(wantedId))))
    || (groups[0] && bestRoute(groups[0]));
  if (!wanted) {
    $("title").textContent = "Belum ada model untuk mode sensitif";
    $("picker-name").textContent = "Tidak ada model";
    $("spec").innerHTML = "";
    $("send").disabled = true;
    return;
  }
  $("send").disabled = false;
  if (model && model.id !== wanted.id && hasMessages()) $("clear").click();
  showModel(wanted);
  syncUrl();
}

function applyMode() {
  setMode(mode);
  document.querySelectorAll(".modes [data-mode]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === mode)));
}
document.querySelector(".modes").addEventListener("click", (e) => {
  const btn = e.target.closest("[data-mode]");
  if (!btn || controller) return;
  mode = btn.dataset.mode;
  applyMode();
  if (all.length) fillModels(model?.id);
});
applyMode();

loadModels().then((data) => {
  all = data.models.filter((m) => m.chat);
  chatUrl = data.chat_url || "";
  fillModels(params.get("model"));
  if (matchMedia("(min-width: 961px)").matches) $("prompt").focus();  // on phones focus would scroll past the inspector
}).catch((err) => {
  $("title").textContent = "Daftar model gagal dimuat";
  $("spec").innerHTML = `<div class="error-box">${esc(err.message)}</div>`;
});
