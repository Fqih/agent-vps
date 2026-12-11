"""Model hub: every 9Router model in one catalog, grouped by family, with a
sandbox page to try any chat model. Binds 127.0.0.1 and is reached over Tailscale
only (`tailscale serve`); the router key stays on the server.

Run: python3 -m modelhub.server
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from digest import load_env, model_config
from modelhub import arka, keys, klip_routes, owui, rank, store, studio
from modelhub.guard import find_secrets

log = logging.getLogger("modelhub")

PORT = int(os.environ.get("MODELHUB_PORT", "8095"))
CHAT_URL = os.environ.get("MODELHUB_CHAT_URL", "")
HERE = Path(__file__).parent
PAGES = {  # fixed whitelist; nothing else on disk is served
    "/": ("index.html", "text/html; charset=utf-8"), "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/try": ("try.html", "text/html; charset=utf-8"), "/docs": ("docs.html", "text/html; charset=utf-8"), "/hub.css": ("hub.css", "text/css; charset=utf-8"),
    "/hub.js": ("hub.js", "text/javascript; charset=utf-8"), "/favicon.svg": ("brand/favicon.svg", "image/svg+xml"),
    "/logos.js": ("logos.js", "text/javascript; charset=utf-8"),
    "/try.js": ("try.js", "text/javascript; charset=utf-8"), "/try.css": ("try.css", "text/css; charset=utf-8"),
    "/studio": ("studio.html", "text/html; charset=utf-8"), "/studio.js": ("studio.js", "text/javascript; charset=utf-8"),
    "/studio-code.js": ("studio-code.js", "text/javascript; charset=utf-8"),
    "/klip": ("klip.html", "text/html; charset=utf-8"), "/klip.js": ("klip.js", "text/javascript; charset=utf-8"),
}
CACHE_SECONDS = 300
MAX_BODY = 200_000
MAX_PROMPT_CHARS = 40_000
MAX_TOKENS = 8192
MAX_FAVORITES = 50
# providers the owner allows to receive NDA/sensitive data (checked their data policy); combos never count
# Host names the hub answers state-changing requests on (DNS-rebinding guard); empty = no check
HOSTS = {h for h in os.environ.get("MODELHUB_HOSTS", "").split(",") if h}
SENSITIVE = tuple(p for p in os.environ.get("MODELHUB_SENSITIVE", "cc,cx").split(",") if p)
TIMEOUT = 300

PROVIDERS = {
    "ag": "Antigravity", "cc": "Claude Code", "cx": "Codex", "gc": "Gemini CLI", "gcli": "Gemini CLI",
    "gh": "GitHub Copilot", "qd": "Qoder", "cbai": "CodeBuddy", "kimi": "Kimi", "ds": "DeepSeek",
    "xai": "xAI", "nvidia": "NVIDIA NIM", "ollama": "Ollama Cloud", "oc": "OpenCode",
    "openrouter": "OpenRouter", "openai": "OpenAI-compatible", "qwen": "Qwen", "combo": "9Router combo",
}
FAMILIES = [  # first match wins; checked against the model name without the provider prefix
    ("Gemini", r"gemini|^gf?model$"), ("Claude", r"claude"),
    ("GPT / OpenAI", r"^gpt|^o\d|^openai/|codex|chat-latest"), ("DeepSeek", r"deepseek|^d(f)?model$"),
    ("Qwen", r"qwen|^q(f)?model"), ("GLM", r"glm"), ("Kimi", r"kimi|^k\d|^kmodel"), ("Grok", r"grok"),
    ("MiniMax", r"minimax|^mmodel$"), ("MiMo", r"mimo"), ("NVIDIA / Meta", r"nemotron|llama"),
]
NON_CHAT = re.compile(r"transcrib|realtime|whisper|tts|asr|moderation|image|video|nvclip|translate|^gpt-live|guard")
ROLES = {"system", "user", "assistant"}

_cache = {"at": 0.0, "models": []}
_recheck = {"provider": None, "done": 0, "total": 0}
_recheck_lock = threading.Lock()


def family(model_id: str, owned_by: str) -> str:
    name = model_id.split("/", 1)[-1].lower()
    if NON_CHAT.search(name):
        return "Audio / image / video"
    if owned_by == "combo" or re.fullmatch(r"auto|lite|efficient|performance|ultimate|[cs]model", name):
        return "Combos / auto"
    return next((fam for fam, pattern in FAMILIES if re.search(pattern, name)), "Other")


def describe(raw: dict) -> dict:
    model_id, owner = raw["id"], raw.get("owned_by") or ""
    provider = model_id.split("/", 1)[0] if "/" in model_id and owner != "combo" else owner
    caps = raw.get("capabilities") or {}
    name = model_id.split("/", 1)[-1] if provider and model_id.startswith(provider + "/") else model_id
    return {
        "id": model_id, "name": name, "provider": provider, "provider_label": PROVIDERS.get(provider, provider),
        "family": family(model_id, owner), "chat": not NON_CHAT.search(name.lower()),
        "sensitive": owner != "combo" and provider in SENSITIVE,
        "context": raw.get("context_length") or caps.get("contextWindow"),
        "max_output": raw.get("max_completion_tokens") or caps.get("maxOutput"),
        "thinking_levels": raw.get("thinking_levels") or [],
        "caps": sorted(k for k in ("vision", "pdf", "reasoning", "tools", "search", "audioInput", "videoInput")
                       if caps.get(k)),
    }


def router(cfg: dict, path: str, body: dict | None = None, timeout: int = 30, key: str | None = None):
    url = cfg.get("base_url", "http://127.0.0.1:20128/v1").rstrip("/") + path
    return urllib.request.urlopen(urllib.request.Request(
        url, data=json.dumps(body).encode() if body is not None else None,
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key or cfg.get('api_key', '')}"}),
        timeout=timeout)


def open_chat(cfg: dict, request: dict):
    """Start a chat stream; reasoning models (GPT-5 family) reject a fixed temperature, so retry once without it."""
    try:
        return router(cfg, "/chat/completions", request, timeout=TIMEOUT)
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", "replace")
        if err.code != 400 or "temperature" not in detail or "temperature" not in request:
            raise urllib.error.HTTPError(err.url, err.code, detail[:500], err.headers, None) from err
    return router(cfg, "/chat/completions", {k: v for k, v in request.items() if k != "temperature"}, timeout=TIMEOUT)


def catalog(cfg: dict, now: float | None = None) -> list:
    now = now or time.time()
    if now - _cache["at"] > CACHE_SECONDS or not _cache["models"]:
        with router(cfg, "/models") as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))["data"]
        _cache.update(at=now, models=sorted((describe(m) for m in data), key=lambda m: (m["family"], m["id"])))
    return _cache["models"]


class SecretsFound(ValueError):
    def __init__(self, kinds: list):
        super().__init__(f"prompt berisi {', '.join(kinds)}; model ini bukan model aman untuk data sensitif")
        self.kinds = kinds


def validate(body: dict, models: list) -> dict:
    """Return the request to forward, or raise ValueError with a message for the user."""
    known = {m["id"]: m for m in models}
    model = known.get(body.get("model"))
    if not model:
        raise ValueError("model tidak dikenal")
    if not model["chat"]:
        raise ValueError("model ini bukan model chat")
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages kosong")
    clean = []
    for msg in messages:
        if not isinstance(msg, dict) or msg.get("role") not in ROLES or not isinstance(msg.get("content"), str):
            raise ValueError("format message salah")
        clean.append({"role": msg["role"], "content": msg["content"]})
    if sum(len(m["content"]) for m in clean) > MAX_PROMPT_CHARS:
        raise ValueError(f"prompt terlalu panjang (maks {MAX_PROMPT_CHARS} karakter)")
    if body.get("mode") == "sensitive" and not model["sensitive"]:
        raise ValueError(f"mode sensitif hanya untuk model dari provider: {', '.join(SENSITIVE) or 'belum ada'}")
    found = [] if model["sensitive"] else find_secrets("\n".join(m["content"] for m in clean))
    if found and body.get("allow_secrets") is not True:
        raise SecretsFound(found)
    out = {"model": model["id"], "messages": clean, "stream": True, "stream_options": {"include_usage": True}}
    if body.get("temperature") is not None:
        out["temperature"] = max(0.0, min(2.0, float(body["temperature"])))
    if body.get("max_tokens"):
        out["max_tokens"] = max(1, min(MAX_TOKENS, int(body["max_tokens"])))
    if body.get("reasoning_effort") in model["thinking_levels"]:
        out["reasoning_effort"] = body["reasoning_effort"]
    return out


def _no_constant(name: str):
    raise ValueError("JSON tidak boleh berisi " + name)


class Handler(BaseHTTPRequestHandler):
    server_version = "modelhub"
    timeout = 60  # a client that stalls mid-request must not hold a thread (or an upload's temp file) forever

    def log_message(self, fmt, *args):
        log.info("%s %s", self.address_string(), fmt % args)

    def send(self, status: int, body: bytes, kind: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status: int, data) -> None:
        self.send(status, json.dumps(data).encode())

    def models_payload(self) -> dict:
        health = store.load("health.json", {})
        results = health.get("results", {})
        models, aa = rank.annotate([dict(m, health=results.get(m["id"])) for m in catalog(self.server.cfg)])
        return {"models": models, "fetched_at": _cache["at"], "chat_url": CHAT_URL,
                "health_checked_at": health.get("checked_at"), "favorites": store.load("favorites.json", []),
                "aa": aa, "sensitive_providers": list(SENSITIVE), "recheck": dict(_recheck)}

    def host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        return not HOSTS or host in HOSTS or host in ("127.0.0.1", "localhost")

    def keys_get(self) -> None:
        password = os.environ.get("ROUTER_DASHBOARD_PASSWORD", "")
        if not password:
            return self.send_json(200, {"enabled": False, "keys": []})
        try:
            return self.send_json(200, {"enabled": True, "keys": keys.list_keys(password)})
        except (keys.LoginFailed, OSError, ValueError) as err:
            return self.send_json(502, {"enabled": True, "error": str(err)})

    def keys_post(self, body) -> None:
        password = os.environ.get("ROUTER_DASHBOARD_PASSWORD", "")
        if not password:
            return self.send_json(409, {"error": "ROUTER_DASHBOARD_PASSWORD belum diisi di modelhub.env"})
        try:
            created = keys.create_key(password, body.get("name") if isinstance(body, dict) else None)
        except ValueError as err:
            return self.send_json(400, {"error": str(err)})
        except (keys.LoginFailed, OSError) as err:
            return self.send_json(502, {"error": str(err)})
        log.info("created 9Router key %r", created.get("name"))
        return self.send_json(201, created)

    def read_json(self, limit: int = MAX_BODY) -> dict:
        # JSON-only POSTs: a cross-site form cannot send this content type without a CORS preflight
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            raise PermissionError("Content-Type harus application/json")
        size = int(self.headers.get("Content-Length") or 0)
        if not 0 < size <= limit:
            raise OverflowError("request terlalu besar")
        return json.loads(self.rfile.read(size), parse_constant=_no_constant)

    def do_GET(self):
        if klip_routes.owns(self.path):
            return klip_routes.handle(self, "GET")
        path = self.path.split("?", 1)[0]
        if path in ("/klip", "/klip.js") and not self.host_ok():
            return self.send_json(403, {"error": "host tidak diizinkan"})
        if path in PAGES:
            name, kind = PAGES[path]
            return self.send(200, (HERE / name).read_bytes(), kind)
        if path == "/api/keys":
            return self.keys_get() if self.host_ok() else self.send_json(403, {"error": "host tidak diizinkan"})
        if path == "/v1/models":
            if not self.bearer():
                return self.openai_error(401, "butuh Authorization: Bearer <9Router key>")
            try:
                models = arka.model_list(catalog(self.server.cfg), store.load("favorites.json", []))
            except OSError as err:
                return self.openai_error(502, f"9Router tidak bisa dihubungi: {err}")
            return self.send_json(200, {"object": "list", "data": models})
        if path == "/api/studio":
            return self.send_json(200, {"models": list(studio.MODELS), "sizes": list(studio.SIZES)})
        if path == "/api/models":
            try:
                return self.send_json(200, self.models_payload())
            except Exception as err:
                log.exception("catalog failed")
                return self.send_json(502, {"error": f"9Router tidak bisa dihubungi: {err}"})
        self.send_json(404, {"error": "not found"})

    def do_PUT(self):
        if klip_routes.owns(self.path):
            return klip_routes.handle(self, "PUT")
        self.send_json(404, {"error": "not found"})

    def do_POST(self):
        if klip_routes.owns(self.path):
            return klip_routes.handle(self, "POST")
        if self.path == "/v1/chat/completions":  # bearer-key API, so no Host check (no cookies to ride on)
            return self.arka_chat()
        if self.path not in ("/api/chat", "/api/favorites", "/api/keys", "/api/recheck", "/api/studio/image"):
            return self.send_json(404, {"error": "not found"})
        if not self.host_ok():
            return self.send_json(403, {"error": "host tidak diizinkan"})
        try:
            body = self.read_json(studio.MAX_BODY if self.path == "/api/studio/image" else MAX_BODY)
        except PermissionError as err:
            return self.send_json(415, {"error": str(err)})
        except OverflowError as err:
            return self.send_json(413, {"error": str(err)})
        except ValueError:
            return self.send_json(400, {"error": "body bukan JSON"})
        if self.path == "/api/favorites":
            return self.save_favorites(body)
        if self.path == "/api/keys":
            return self.keys_post(body)
        if self.path == "/api/recheck":
            return self.start_recheck(body)
        if self.path == "/api/studio/image":
            return self.studio_image(body)
        try:
            request = validate(body, catalog(self.server.cfg))
        except SecretsFound as err:
            return self.send_json(422, {"error": str(err), "secrets": err.kinds})
        except (ValueError, TypeError) as err:
            return self.send_json(400, {"error": str(err)})
        try:
            upstream = open_chat(self.server.cfg, request)
        except urllib.error.HTTPError as err:
            return self.send_json(502, {"error": f"9Router {err.code}: {err.msg}"})
        except OSError as err:
            return self.send_json(502, {"error": f"9Router tidak bisa dihubungi: {err}"})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        with upstream:
            try:
                for line in upstream:  # relay SSE line by line so the browser sees tokens as they arrive
                    self.wfile.write(line)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                log.info("client closed the stream")


    def studio_image(self, body) -> None:
        try:
            request = studio.image_request(body)
        except ValueError as err:
            return self.send_json(400, {"error": str(err)})
        try:
            with router(self.server.cfg, "/images/generations", request, timeout=TIMEOUT) as resp:
                image = studio.first_image(json.loads(resp.read()))
        except urllib.error.HTTPError as err:
            detail = err.read().decode("utf-8", "replace")
            log.warning("studio %s failed: %s %s", request["model"], err.code, detail[:2000])
            return self.send_json(502, {"error": studio.router_error(request["model"], err.code, detail)})
        except OSError as err:
            return self.send_json(502, {"error": f"9Router tidak bisa dihubungi: {err}"})
        except ValueError as err:
            return self.send_json(502, {"error": str(err)})
        log.info("studio %s %s", request["model"], "revise" if "image" in request else "generate")
        return self.send_json(200, {"image": image, "model": request["model"]})

    def bearer(self) -> str:
        auth = self.headers.get("Authorization") or ""
        return auth[7:].strip() if auth[:7].lower() == "bearer " else ""

    def openai_error(self, status: int, message: str) -> None:
        self.send_json(status, {"error": {"message": message, "type": "arka_error"}})

    def arka_chat(self) -> None:
        key = self.bearer()
        if not key:
            return self.openai_error(401, "butuh Authorization: Bearer <9Router key>")
        try:
            body = self.read_json()
            found = arka.targets(body.get("model"), catalog(self.server.cfg))
            safe = arka.safe_targets(found, body.get("messages") or [])
            requests = [arka.prepare(body, model) for model in safe]
        except (PermissionError, OverflowError, ValueError, AttributeError) as err:
            return self.openai_error(400, str(err))
        except OSError as err:
            return self.openai_error(502, f"9Router tidak bisa dihubungi: {err}")
        if not requests:
            return self.openai_error(422, "prompt berisi data rahasia; tidak ada model aman di daftar ARKA_MODELS")
        errors = []
        for request in requests:  # first model that answers wins; a rejected key ends the walk
            try:
                upstream = router(self.server.cfg, "/chat/completions", request, timeout=TIMEOUT, key=key)
                break
            except urllib.error.HTTPError as err:
                if err.code == 401:
                    return self.openai_error(401, "9Router menolak API key")
                errors.append(f"{request['model']}: {err.code}")
            except OSError as err:
                errors.append(f"{request['model']}: {err}")
        else:
            return self.openai_error(502, "semua model gagal (" + "; ".join(errors) + ")")
        with upstream:
            if not request.get("stream"):
                return self.send(200, upstream.read())
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                for line in upstream:
                    self.wfile.write(line)
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                log.info("client closed the stream")

    def save_favorites(self, body) -> None:
        known = {m["id"] for m in catalog(self.server.cfg)}
        ids = body.get("ids") if isinstance(body, dict) else None
        if not isinstance(ids, list) or len(ids) > MAX_FAVORITES or not all(i in known for i in ids):
            return self.send_json(400, {"error": f"ids harus daftar model yang dikenal (maks {MAX_FAVORITES})"})
        ids = list(dict.fromkeys(ids))
        store.save("favorites.json", ids)
        key = os.environ.get("OWUI_API_KEY", "")
        if key:
            threading.Thread(target=pin_favorites, args=(key, ids), daemon=True).start()
        self.send_json(200, {"favorites": ids, "portal_sync": bool(key)})


    def start_recheck(self, body) -> None:
        """Re-probe one provider's failing models in the background; progress shows in /api/models."""
        provider = body.get("provider") if isinstance(body, dict) else None
        models = [m for m in catalog(self.server.cfg) if m["chat"] and m["provider"] == provider]
        if not models:
            return self.send_json(400, {"error": "provider tidak dikenal"})
        results = store.load("health.json", {}).get("results", {})
        ids = [m["id"] for m in models if not (results.get(m["id"]) or {}).get("ok")]
        if not ids:
            return self.send_json(200, {"provider": provider, "total": 0})
        with _recheck_lock:
            if _recheck["provider"]:
                return self.send_json(409, {"error": f"cek ulang {_recheck['provider']} masih jalan"})
            _recheck.update(provider=provider, done=0, total=len(ids))
        threading.Thread(target=run_recheck, args=(self.server.cfg, ids), daemon=True).start()
        self.send_json(202, dict(_recheck))


def run_recheck(cfg: dict, ids: list) -> None:
    from modelhub import health  # health imports this module
    try:
        health.recheck(cfg, ids, os.environ.get("OWUI_API_KEY", ""),
                       progress=lambda done: _recheck.update(done=done))
    except Exception:
        log.exception("recheck failed")
    finally:
        _recheck.update(provider=None, done=0, total=0)


def install_guard(key: str) -> None:
    try:
        owui.install_guard(key, SENSITIVE)
        log.info("sensitive guard active in Open WebUI for %s", ", ".join(SENSITIVE))
    except Exception:
        log.exception("installing the sensitive guard in Open WebUI failed")


def pin_favorites(key: str, ids: list) -> None:
    try:
        owui.set_pins(key, ids)
    except Exception:
        log.exception("pinning favorites in Open WebUI failed")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.daemon_threads = True
    server.cfg = model_config(load_env())
    klip_routes.configure()
    threading.Thread(target=klip_routes.cleanup_loop, daemon=True).start()
    if os.environ.get("OWUI_API_KEY"):
        threading.Thread(target=install_guard, args=(os.environ["OWUI_API_KEY"],), daemon=True).start()
    log.info("model hub on 127.0.0.1:%d", PORT)
    server.serve_forever()


if __name__ == "__main__":
    main()
