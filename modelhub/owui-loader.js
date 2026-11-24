// Open WebUI loads /static/loader.js on every page (empty by default). This one shows a
// "Model Hub" entry in the sidebar, right under Search.
// Svelte owns the sidebar DOM: inserting a node there breaks its updates (chat list stuck on
// "Loading...", menus dead). So the entry lives outside the app, appended to <body>, and the
// gap under Search is made with CSS only; the entry is then positioned over that gap.
(() => {
  // the hub is tailnet only: :8443 over Tailscale HTTPS, :8095 over plain HTTP. Through the public
  // tunnel (chat.faqihhakim.tech) the link only shows for the owner, who reaches it as agent-vps on the tailnet.
  const TAILNET = location.hostname === "agent-vps" || location.hostname.endsWith(".ts.net") || location.hostname.startsWith("100.");
  const HUB = !TAILNET ? "http://agent-vps:8095/"
    : location.protocol === "https:" ? `https://${location.hostname}:8443/` : `http://${location.hostname}:8095/`;
  const ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" width="16" height="16"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></svg>';
  const GAP = 36;

  const style = document.createElement("style");
  style.textContent = `#sidebar-search-button { margin-bottom: ${GAP}px; }
    .modelhub-link { position: fixed; z-index: 60; display: flex; align-items: center; gap: 12px; height: ${GAP - 4}px;
      padding: 0 8px; border-radius: 12px; font-size: 14px; color: inherit; text-decoration: none; }
    .modelhub-link:hover { background: rgba(127, 127, 127, .12); }`;

  const link = document.createElement("a");
  link.className = "modelhub-link";
  link.href = HUB;
  link.title = link.ariaLabel = "Buka Model Hub";
  link.innerHTML = `${ICON}<span>Model Hub</span>`;
  link.hidden = true;

  // guests through the tunnel never see the hub link; the role comes from the portal's own session
  let admin = false;
  const isAdmin = () => admin;
  if (!TAILNET) {
    fetch("/api/v1/auths/", { headers: { Authorization: `Bearer ${localStorage.token || ""}` } })
      .then((r) => (r.ok ? r.json() : {}))
      .then((u) => { admin = u.role === "admin"; schedule(); })
      .catch(() => {});
  }

  let queued = false;
  function place() {
    queued = false;
    const search = document.getElementById("sidebar-search-button");
    const box = search && search.getBoundingClientRect();
    if (!box || !box.width || (!TAILNET && !isAdmin())) return void (link.hidden = true);
    const color = getComputedStyle(search).color;
    Object.assign(link.style, { top: `${box.bottom + 2}px`, left: `${box.left}px`, width: `${box.width}px`, color });
    link.hidden = false;
  }
  const schedule = () => { if (!queued) { queued = true; requestAnimationFrame(place); } };

  function mount() {
    document.head.append(style);
    document.body.append(link);
    new MutationObserver(schedule).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });
    addEventListener("resize", schedule);
    addEventListener("transitionend", schedule, true); // sidebar slide in/out
    schedule();
  }
  if (document.body) mount(); else addEventListener("DOMContentLoaded", mount);
})();
