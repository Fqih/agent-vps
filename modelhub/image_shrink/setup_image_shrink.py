"""Install image_shrink as an active global filter in Open WebUI. Run on agent-vps."""
import json
import os
import sys
import urllib.request

BASE = "http://127.0.0.1:3010"
FID = "image_shrink"
KEY = next(l.split("=", 1)[1].strip() for l in open(os.path.expanduser("~/.config/modelhub.env"))
           if l.startswith("OWUI_API_KEY="))


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]


payload = {"id": FID, "name": "Image shrink", "content": open(sys.argv[1]).read(),
           "meta": {"description": "Downscale oversized chat images for every model"}}
status, _ = call("GET", f"/api/v1/functions/id/{FID}")
path = f"/api/v1/functions/id/{FID}/update" if status == 200 else "/api/v1/functions/create"
status, res = call("POST", path, payload)
print("function", path, status, "ok" if status == 200 else res)
if status != 200:
    sys.exit(1)
if not res.get("is_active"):
    res = call("POST", f"/api/v1/functions/id/{FID}/toggle")[1]
if not res.get("is_global"):
    res = call("POST", f"/api/v1/functions/id/{FID}/toggle/global")[1]
print("active", res.get("is_active"), "global", res.get("is_global"))
