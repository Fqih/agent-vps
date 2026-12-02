"""Install the baca_url and lamaran tools in Open WebUI (owner only). Run on agent-vps from this folder.

baca_url and kondisi become default tools on every model without its own tool list; lamaran goes on Arka Karier.
"""
import json
import os
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:3010"


def env(path, name):
    return next(l.split("=", 1)[1].strip() for l in open(os.path.expanduser(path)) if l.startswith(name + "="))


KEY = env("~/.config/modelhub.env", "OWUI_API_KEY")
TOOLS = {
    "baca_url": ("Baca URL", "Membaca isi halaman web publik"),
    "lamaran": ("Tracker lamaran", "Membaca tracker lamaran kerja Faqih"),
    "kondisi": ("Kondisi", "Kondisi VPS, provider 9Router, agenda, lamaran, GitHub"),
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


for tool_id, (name, description) in TOOLS.items():
    form = {"id": tool_id, "name": name, "content": open(f"{tool_id}.py").read(), "meta": {"description": description}}
    status, _ = call("GET", f"/api/v1/tools/id/{tool_id}")
    path = f"/api/v1/tools/id/{tool_id}/update" if status == 200 else "/api/v1/tools/create"
    print(tool_id, call("POST", path, form)[0])

for tool_id in ("lamaran", "kondisi"):
    print(tool_id, "valves", call("POST", f"/api/v1/tools/id/{tool_id}/valves/update",
                                  {"STATUS_TOKEN": env("~/.hermes/hermes.env", "STATUS_TOKEN")})[0])

_, config = call("GET", "/api/v1/configs/models")
config["DEFAULT_MODEL_METADATA"] = dict(config.get("DEFAULT_MODEL_METADATA") or {}, toolIds=["baca_url", "kondisi"])
print("default tools", call("POST", "/api/v1/configs/models", config)[0])
