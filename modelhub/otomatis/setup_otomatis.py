"""Install the 'Arka Otomatis' pipe in Open WebUI (admin-only, pinned). Run on agent-vps: python3 setup_otomatis.py otomatis_pipe.py"""
import json
import os
import sys
import urllib.request

BASE = "http://127.0.0.1:3010"
FID = "arka_otomatis"


def env(path, name):
    for line in open(os.path.expanduser(path)):
        if line.startswith(name + "="):
            return line.split("=", 1)[1].strip()
    sys.exit(f"{name} missing in {path}")


KEY = env("~/.config/modelhub.env", "OWUI_API_KEY")


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]


function = {"id": FID, "name": "Arka Otomatis", "content": open(sys.argv[1]).read(),
            "meta": {"description": "Pilih model sendiri per pesan: kode ke Claude, gambar ke GPT, pertanyaan singkat "
                                    "ke Flash, rahasia hanya ke Claude/Codex; pindah otomatis kalau model gagal"}}
status, _ = call("GET", f"/api/v1/functions/id/{FID}")
path = f"/api/v1/functions/id/{FID}/update" if status == 200 else "/api/v1/functions/create"
status, res = call("POST", path, function)
print("function", path, status, "ok" if status == 200 else res)
if status != 200:
    sys.exit(1)
if not res.get("is_active"):
    print("toggle", call("POST", f"/api/v1/functions/id/{FID}/toggle")[0])
status, res = call("POST", f"/api/v1/functions/id/{FID}/valves/update",
                   {"ROUTER_KEY": env("~/.config/open-webui.env", "OPENAI_API_KEY")})
print("valves", status, "ok" if status == 200 else res)
call("GET", "/api/models?refresh=true")

status, config = call("GET", "/api/v1/configs/models")
pins = config.get("DEFAULT_PINNED_MODELS") or ""
pinned = [p for p in pins.split(",") if p and p != FID]
config["DEFAULT_PINNED_MODELS"] = ",".join([FID, *pinned])
print("pin", call("POST", "/api/v1/configs/models", config)[0])
