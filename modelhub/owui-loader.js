// Open WebUI loads /static/loader.js on every page (empty by default). This one adds a
// "Model Hub" entry to the sidebar, cloned from the New Chat item so it matches the theme.
// Mounted read-only by open-webui.sh; Open WebUI re-renders the sidebar, so an observer keeps it there.
(() => {
  // the hub is served on :8443 over Tailscale HTTPS and on :8095 over plain HTTP
  const HUB = location.protocol === "https:" ? `https://${location.hostname}:8443/` : `http://${location.hostname}:8095/`;
  const ICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" class="size-4"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/></svg>';

  function addLink() {
    document.querySelectorAll("#sidebar-new-chat-button").forEach((chat) => {
      const row = chat.parentElement;
      if (!row || row.parentElement.querySelector(":scope > .modelhub-link")) return;
      const copy = row.cloneNode(true);
      copy.classList.add("modelhub-link");
      const link = copy.querySelector("a");
      link.removeAttribute("id");
      link.href = HUB;
      link.title = "Model Hub";
      link.setAttribute("aria-label", "Buka Model Hub");
      const icon = link.querySelector("div");
      if (icon) icon.innerHTML = ICON;
      const label = link.querySelector(".leading-5");
      if (label) label.textContent = "Model Hub";
      [...link.children].slice(2).forEach((extra) => extra.remove()); // shortcut hints, badges
      const search = row.parentElement.querySelector(":scope > div:has(#sidebar-search-button)");
      (search || row).after(copy);
    });
  }

  new MutationObserver(addLink).observe(document.documentElement, { childList: true, subtree: true });
  addLink();
})();
