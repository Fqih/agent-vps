"""9Router API keys from the hub's docs page.

9Router has no public key API; its dashboard routes (/api/keys) need a login session.
Each call logs in with ROUTER_DASHBOARD_PASSWORD (modelhub.env, filled in by the owner)
and keeps the session cookie in memory for that call only.
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import re
import urllib.error
import urllib.request

ROUTER_ROOT = os.environ.get("ROUTER_ROOT", "http://127.0.0.1:20128")
NAME = re.compile(r"[\w .@-]{1,40}")


class LoginFailed(Exception):
    pass


def _session(password: str):
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    req = urllib.request.Request(ROUTER_ROOT + "/api/auth/login", data=json.dumps({"password": password}).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with opener.open(req, timeout=15) as resp:
            ok = json.loads(resp.read() or b"{}").get("success")
    except urllib.error.HTTPError as err:
        raise LoginFailed(f"login dashboard 9Router ditolak ({err.code})") from None
    if not ok:
        raise LoginFailed("login dashboard 9Router gagal")
    return opener


def _call(password: str, method: str, path: str, body=None):
    opener = _session(password)
    req = urllib.request.Request(ROUTER_ROOT + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    with opener.open(req, timeout=15) as resp:
        return json.loads(resp.read() or b"null")


def mask(key: str) -> str:
    return f"{key[:6]}…{key[-4:]}" if key and len(key) > 12 else "…"


def list_keys(password: str) -> list:
    keys = _call(password, "GET", "/api/keys").get("keys") or []
    return [{"id": k.get("id"), "name": k.get("name"), "key": mask(k.get("key", "")),
             "created_at": k.get("createdAt") or k.get("created_at")} for k in keys]


def create_key(password: str, name: str) -> dict:
    """Returns the full key once; it is never stored or logged by the hub."""
    if not NAME.fullmatch(name or ""):
        raise ValueError("nama key 1-40 karakter: huruf, angka, spasi, . - _ @")
    data = _call(password, "POST", "/api/keys", {"name": name})
    return {"id": data.get("id"), "name": data.get("name"), "key": data.get("key")}
