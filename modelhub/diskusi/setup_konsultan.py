"""Install the 'Arka Konsultan' pipe in Open WebUI (admin-only model). Run on agent-vps."""
import json
import os
import sys
import urllib.request

BASE = "http://127.0.0.1:3010"
FID = "arka_konsultan"


def env(path, name, default=None):
    value = next((l.split("=", 1)[1].strip() for l in open(os.path.expanduser(path)) if l.startswith(name + "=")),
                 default)
    if value is None:
        sys.exit(f"{name} missing in {path}")
    return value


KEY = env("~/.config/modelhub.env", "OWUI_API_KEY")
FUNCTION = {
    "id": FID,
    "name": "Arka Konsultan",
    "content": open(sys.argv[1]).read(),
    "meta": {"description": "Panel Claude, GPT, DeepSeek: brainstorming ide, /dokumen (BRD, PRD, arsitektur, tasks ke repo), /desain (prototipe)"},
}


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]


status, current = call("GET", f"/api/v1/functions/id/{FID}")
path = f"/api/v1/functions/id/{FID}/update" if status == 200 else "/api/v1/functions/create"
status, res = call("POST", path, FUNCTION)
print("function", path, status, "ok" if status == 200 else res)
if status != 200:
    sys.exit(1)
if not res.get("is_active"):
    print("toggle", call("POST", f"/api/v1/functions/id/{FID}/toggle")[0])
valves = {
    "ROUTER_KEY": env("~/.config/open-webui.env", "OPENAI_API_KEY"),
    "GITHUB_TOKEN": env("~/.config/modelhub.env", "GITHUB_REPO_TOKEN", ""),
    "TG_TOKEN": env("~/.config/telegram.env", "TELEGRAM_BOT_TOKEN", ""),
    "TG_CHAT": env("~/.config/telegram.env", "TELEGRAM_CHAT_ID", ""),
}
status, res = call("POST", f"/api/v1/functions/id/{FID}/valves/update", valves)
print("valves", status, "ok" if status == 200 else res, "| github token:", "set" if valves["GITHUB_TOKEN"] else "missing")
sys.exit(0 if status == 200 else 1)
