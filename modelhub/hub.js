// Shared bits for the catalog and the sandbox page.
const svg = (d) => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${d}</svg>`;

const CAPS = {
  vision: { label: "Gambar", icon: svg('<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>') },
  reasoning: { label: "Reasoning", icon: svg('<path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-3.6 10.8c.6.5.6 1.2.6 2.2h6c0-1 0-1.7.6-2.2A6 6 0 0 0 12 3z"/>') },
  tools: { label: "Tools", icon: svg('<path d="M8 6 2 12l6 6M16 6l6 6-6 6"/>') },
  pdf: { label: "PDF", icon: svg('<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h4"/>') },
  search: { label: "Web search", icon: svg('<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>') },
  audioInput: { label: "Audio", icon: svg('<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>') },
};

function fmtTokens(n) {
  if (!n) return "?";
  if (n >= 1e6) return `${+(n / 1e6).toFixed(n % 1e6 ? 1 : 0)}M`;
  return `${Math.round(n / 1000)}K`;
}

// context window on a log scale: 4K fills nothing, 2M fills the bar
function ctxPercent(n) {
  if (!n) return 0;
  return Math.max(4, Math.min(100, ((Math.log2(n) - 12) / 9) * 100));
}

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

async function loadModels() {
  const res = await fetch("/api/models");
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

// over Tailscale HTTPS the portal lives on :443 of the same host; over plain HTTP use the server's URL
function portalBase(chatUrl) {
  if (location.protocol === "https:") return `https://${location.hostname}`;
  return (chatUrl || "").replace(/\/$/, "");
}

// why a check failed, from the provider's error text: a rate limit usually clears on its own, a login does not
function failReason(h) {
  const e = h?.error || "";
  if (/\b429\b|rate.?limit|quota|too many requests/i.test(e)) return { cls: "quota", label: "Kuota habis" };
  if (/\b40[13]\b|expired|unauthori[sz]ed|invalid.*token/i.test(e)) return { cls: "bad", label: "Perlu login" };
  return { cls: "bad", label: "Downtime" };
}

function healthBadge(h) {
  if (!h) return "";
  if (h.ok) return `<span class="health ok ${speedClass(h.ms)}" title="Lolos health check">${(h.ms / 1000).toFixed(1)} dtk</span>`;
  const why = failReason(h);
  return `<span class="health ${why.cls}" title="${esc(h.error || "gagal cek harian")}">${why.label}</span>`;
}

const STAR = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m12 3 2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z"/></svg>';

const TIER_ORDER = ["S", "A", "B", "C", "D", "?"];
const TIER_LABEL = { S: "Tier S", A: "Tier A", B: "Tier B", C: "Tier C", D: "Tier D", "?": "Belum dinilai" };

function scoreBadge(rating) {
  if (!rating) return "";
  if (rating.source === "arka") {
    const failed = rating.failed?.length ? `; salah: ${rating.failed.join(", ")}` : "";
    const title = `Arka eval (dinilai sendiri, bukan Artificial Analysis): ${rating.correct}/${rating.total} soal benar${failed}`;
    return `<span class="score arka tier-${rating.tier}" title="${esc(title)}"><b>${rating.tier}</b>${rating.correct}/${rating.total}<i>Arka</i></span>`;
  }
  const title = `Artificial Analysis Intelligence Index: ${rating.score} (${rating.name})${rating.approx ? ", perkiraan dari model dasar" : ""}`;
  return `<span class="score tier-${rating.tier}" title="${esc(title)}"><b>${rating.tier}</b>${rating.approx ? "≈" : ""}${rating.score.toFixed(1)}</span>`;
}

// who makes the model (not who serves it): name patterns first, then the catalog family
const VENDOR_RULES = [
  ["anthropic", /claude/], ["openai", /^(gpt|o\d|codex|chat-latest|openai|whisper|omni-moderation|dall-e|sora|tts-)/],
  ["google", /gemini|gemma/], ["microsoft", /copilot|^mai-/], ["tencent", /^hy\d|hunyuan/], ["alibaba", /^wan\d/],
  ["xai", /grok/], ["deepseek", /deepseek/], ["qwen", /qwen|qwq/], ["zhipu", /glm/], ["moonshot", /kimi|moonshot/],
  ["minimax", /minimax/], ["xiaomi", /mimo/], ["nvidia", /nemotron|nvidia|nvclip|parakeet|riva|canary|cosmos/], ["meta", /llama/],
  ["mistral", /mistral|codestral|devstral|magistral/],
];
const VENDOR_BY_FAMILY = { Gemini: "google", Claude: "anthropic", "GPT / OpenAI": "openai", DeepSeek: "deepseek",
  Qwen: "qwen", GLM: "zhipu", Kimi: "moonshot", Grok: "xai", MiniMax: "minimax", MiMo: "xiaomi" };

function vendorOf(g) {
  return VENDOR_RULES.find(([, re]) => re.test(g.key))?.[0] || VENDOR_BY_FAMILY[g.family] || null;
}

function vendorMark(g) {
  const v = typeof LOGOS === "object" ? LOGOS[vendorOf(g)] : null;
  if (!v && g.family === "Combos / auto") return `<span class="mark combo" title="Combo 9Router"><img src="/favicon.svg" alt=""></span>`;
  if (!v) return `<span class="mark mono" aria-hidden="true">${esc(g.name.charAt(0))}</span>`;
  return `<span class="mark" style="--brand:${v.color || "var(--ink)"}" title="${esc(v.label)}">`
    + `<svg viewBox="0 0 24 24" fill="currentColor" fill-rule="${v.rule}" aria-hidden="true">${v.body}</svg></span>`;
}

function vendorLabel(g) {
  const known = typeof LOGOS === "object" && LOGOS[vendorOf(g)]?.label;
  return known || (g.family === "Combos / auto" ? "Combo 9Router" : "");
}

// latency colour: under 2 s fast, up to 5 s steady, slower than that slow
function speedClass(ms) {
  return ms < 2000 ? "fast" : ms <= 5000 ? "steady" : "slow";
}

// spotlight tint per maker; unknown makers fall back to their logo colour, then the accent
const GLOW = { anthropic: "#f59e0b", deepseek: "#4d6bfe", openai: "#10b981", google: "#4285f4", xai: "#9aa4b1" };
function glowOf(g) {
  if (g.family === "Combos / auto") return "#a855f7";
  const v = vendorOf(g);
  return GLOW[v] || (typeof LOGOS === "object" && LOGOS[v]?.color) || "var(--accent)";
}

// bento size for one card: the best-rated models of a section get the 2x2 hero, multimodal models with
// several routes stand tall, sub-second models lie wide, the rest stay compact
function bentoSpan(g, heroes) {
  if (!g.chat) return "compact";
  if (heroes.has(g.key)) return "hero";
  if (g.routes.length > 1 && (g.caps.includes("vision") || g.caps.includes("audioInput"))) return "tall";
  if (g.health?.ok && g.health.ms < 1000) return "wide";
  return "compact";
}

// heroes per section: top 2 rated chat models in sections of 5+, the top one in sections of 2-4
function pickHeroes(gs) {
  const n = gs.length >= 5 ? 2 : gs.length >= 2 ? 1 : 0;
  return new Set(gs.filter((g) => g.chat && g.rating).sort((a, b) => (b.rating.share ?? 0) - (a.rating.share ?? 0))
    .slice(0, n).map((g) => g.key));
}

// the tier as a pill; a dashed border marks scores from our own Arka eval
function gradeBadge(rating) {
  if (!rating) return `<span class="grade none" title="Belum dinilai"><b>?</b></span>`;
  const arka = rating.source === "arka";
  const title = arka
    ? `Arka eval: ${rating.correct}/${rating.total} soal benar${rating.failed?.length ? `; salah: ${rating.failed.join(", ")}` : ""}`
    : `Artificial Analysis Intelligence Index ${rating.score} (${rating.name})${rating.approx ? ", perkiraan dari model dasar" : ""}`;
  const small = arka ? `${rating.correct}/${rating.total}` : `${rating.approx ? "≈" : ""}${rating.score.toFixed(1)}`;
  return `<span class="grade tier-${rating.tier}${arka ? " self" : ""}" title="${esc(title)}"><b>${rating.tier}</b> <small>${small}</small></span>`;
}

function getMode() {
  try { return localStorage.getItem("modelhub-mode") === "sensitive" ? "sensitive" : "public"; } catch { return "public"; }
}
function setMode(mode) {
  try { localStorage.setItem("modelhub-mode", mode); } catch { /* private window: mode lasts for this page only */ }
  document.documentElement.dataset.mode = mode;
}

const AA_CREDIT = (meta) => meta?.fetched_at
  ? `Skor kecerdasan dari <a href="https://artificialanalysis.ai/" target="_blank" rel="noopener">Artificial Analysis</a> Intelligence Index v${esc(meta.version)}, diperbarui ${new Date(meta.fetched_at * 1000).toLocaleDateString("id-ID", { day: "numeric", month: "short", year: "numeric" })}. Tanda ≈ berarti skor model dasarnya.`
    + (meta.arka_items ? ` Model yang tidak dinilai AA diuji sendiri lewat <b>Arka eval</b> (${meta.arka_items} soal: matematika, logika, tracing kode, format, terjemahan); tier-nya relatif ke skor Arka terbaik, jadi tidak bisa dibandingkan langsung dengan angka AA.` : "")
  : "";

// One card per model name: the same model reached through several providers ("jalur") is grouped,
// so the UI shows names first and provider prefixes only where they matter (sandbox, docs, API).
function routeKey(id) {
  return id.split("/").pop().toLowerCase().replace(/(:free|:cloud|-free)$/, "");
}

const ACRONYMS = { gpt: "GPT", glm: "GLM", oss: "OSS", vl: "VL", ai: "AI", xhigh: "XHigh" };
const EFFORT_SUFFIX = /-(minimal|low|medium|high|xhigh|max)$/;
const titleWord = (w) => ACRONYMS[w] || w.charAt(0).toUpperCase() + w.slice(1);

// "Gemini 4 Neon High": the AA base name when known, plus the thinking level, variant and 1M marker from the id
// (AA scores -review/-highspeed variants as their base model, so the suffix must come from the id)
const VARIANT_SUFFIX = /-(review|highspeed)$/;
function displayName(key, aa) {
  const long = /\[1m\]$/.test(key);
  let bare = key.replace(/\[1m\]$/, "");
  const variant = (bare.match(VARIANT_SUFFIX) || [])[1];
  if (aa && variant) bare = bare.replace(VARIANT_SUFFIX, "");
  const effort = (bare.match(EFFORT_SUFFIX) || [])[1];
  const base = aa ? aa.name.replace(/\s*\(.*\)$/, "") : (effort ? bare.replace(EFFORT_SUFFIX, "") : bare).split("-").map(titleWord).join(" ");
  return [base, effort && titleWord(effort), aa && variant && titleWord(variant), long && "1M"].filter(Boolean).join(" ");
}

function groupModels(models) {
  const map = new Map();
  for (const m of models) {
    const k = routeKey(m.id);
    if (!map.has(k)) map.set(k, []);
    map.get(k).push(m);
  }
  return [...map].map(([key, routes]) => {
    const aa = routes.find((r) => r.aa && !r.aa.approx)?.aa || routes.find((r) => r.aa)?.aa || null;
    const arka = routes.filter((r) => r.arka).sort((a, b) => b.arka.share - a.arka.share)[0]?.arka;
    // AA wins when it knows the model; otherwise our own eval (tiered on its own scale)
    const rating = aa || (arka ? { ...arka, source: "arka" } : null);
    const ok = routes.filter((r) => r.health?.ok);
    const max = (f) => Math.max(0, ...routes.map((r) => r[f] || 0)) || null;
    return {
      key, name: displayName(key, aa), routes, aa, rating, family: routes[0].family,
      chat: routes.some((r) => r.chat), sensitive: routes.some((r) => r.sensitive),
      caps: [...new Set(routes.flatMap((r) => r.caps))], context: max("context"), max_output: max("max_output"),
      health: ok.length ? { ok: true, ms: Math.min(...ok.map((r) => r.health.ms)) } : routes.find((r) => r.health)?.health || null,
    };
  });
}

// the route a click opens: healthy first, then allowed for sensitive data
function bestRoute(group) {
  const pool = group.routes.filter((r) => r.chat);
  return pool.find((r) => r.health?.ok && r.sensitive) || pool.find((r) => r.health?.ok) || pool[0] || group.routes[0];
}
