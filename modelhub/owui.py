"""Open WebUI admin calls: hide models that fail the health check, pin favorites.

Needs OWUI_API_KEY (an admin API key, Settings > Account > API keys). Only models
this module hid itself are ever restored, so manual edits in Open WebUI are kept.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

OWUI_URL = os.environ.get("OWUI_URL", "http://127.0.0.1:3010")
GUARD_ID = "sensitive_guard"
HIDDEN_NOTE = "Disembunyikan otomatis oleh Model Hub karena gagal health check."


def api(key: str, method: str, path: str, body=None):
    req = urllib.request.Request(
        OWUI_URL + path, method=method, data=json.dumps(body).encode() if body is not None else None,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read() or b"null")


def _toggle(key: str, model_id: str) -> None:
    api(key, "POST", "/api/v1/models/model/toggle?id=" + urllib.parse.quote(model_id, safe=""))


def sync_hidden(key: str, failing: set, managed: dict) -> dict:
    """Hide failing models, restore the ones we hid that pass again. Returns the new managed state.

    managed = {"created": [...], "toggled": [...]}: rows we created (deleted on recovery) and rows that
    already existed and we switched off (switched back on at recovery).
    """
    created, toggled = set(managed.get("created", [])), set(managed.get("toggled", []))
    rows = {row["id"]: row for row in api(key, "GET", "/api/v1/models/base") or []}
    new_rows = []
    for model_id in sorted(failing - created - toggled):
        row = rows.get(model_id)
        if row is None:
            new_rows.append({"id": model_id, "name": model_id, "meta": {"description": HIDDEN_NOTE},
                             "params": {}, "is_active": False})
        elif row.get("is_active", True):
            _toggle(key, model_id)
            toggled.add(model_id)
    if new_rows:
        api(key, "POST", "/api/v1/models/import", {"models": new_rows})
        created.update(r["id"] for r in new_rows)
    for model_id in sorted(created - failing):
        if model_id in rows:
            api(key, "POST", "/api/v1/models/model/delete", {"id": model_id})
        created.discard(model_id)
    for model_id in sorted(toggled - failing):
        if model_id in rows and not rows[model_id].get("is_active", True):
            _toggle(key, model_id)
        toggled.discard(model_id)
    return {"created": sorted(created), "toggled": sorted(toggled)}


PROVIDER_LABELS = {
    "ag": "Antigravity", "cc": "Claude Code", "cx": "Codex", "ds": "DeepSeek", "gh": "Copilot", "oc": "OpenCode",
    "openai": "OpenAI", "openrouter": "OpenRouter", "nvidia": "NVIDIA",
}
WORDS = {"gpt": "GPT", "glm": "GLM", "deepseek": "DeepSeek", "minimax": "MiniMax", "oss": "OSS", "vl": "VL",
         "tts": "TTS", "ai": "AI", "xs": "XS"}


def pretty_name(model_id: str) -> str:
    """Display name without slashes: 'cx/gpt-6.2-sol' -> 'GPT 6.2 Sol (Codex)'."""
    provider, _, rest = model_id.partition("/") if "/" in model_id else ("", "", model_id)
    last = re.sub(r"\[(\w+)\]", r"-\1", rest.split("/")[-1]).replace(":", "-")
    words = []
    for token in filter(None, last.split("-")):
        prev = words[-1] if words else ""
        if token.isdigit() and re.fullmatch(r"\d{4}(-\d\d)*", prev) and len(token) == 2:
            words[-1] += "-" + token  # date: 2024-07-18
        elif token.isdigit() and len(token) <= 2 and re.fullmatch(r"\d{1,2}(\.\d{1,2})*", prev):
            words[-1] += "." + token  # claude-opus-5-5 -> 5.5
        elif token.lower() in WORDS:
            words.append(WORDS[token.lower()])
        elif re.fullmatch(r"\d+[bmk]", token):
            words.append(token.upper())  # 12b -> 12B, 1m -> 1M
        else:
            words.append(token[0].upper() + token[1:])
    name = " ".join(words)
    return f"{name} ({PROVIDER_LABELS.get(provider, provider)})" if provider else name


def sync_names(key: str) -> int:
    """Give every 9Router model a readable name in the portal; manual names are kept. Returns rows changed."""
    rows = {row["id"]: row for row in api(key, "GET", "/api/v1/models/base") or []}
    models = (api(key, "GET", "/api/models") or {}).get("data", [])
    live = {m["id"] for m in models
            if not m.get("pipe") and not (m.get("info") or {}).get("base_model_id")}
    new_rows = [{"id": i, "name": pretty_name(i), "meta": {"auto_name": True}, "params": {}, "is_active": True}
                for i in sorted(live - rows.keys())]
    if new_rows:
        api(key, "POST", "/api/v1/models/import", {"models": new_rows})
    updated = 0
    for model_id, row in sorted(rows.items()):
        meta = row.get("meta") or {}
        auto = meta.get("auto_name") or row.get("name") == model_id or "/" in (row.get("name") or "")
        if auto and row.get("name") != pretty_name(model_id):
            api(key, "POST", "/api/v1/models/model/update",
                dict(row, name=pretty_name(model_id), meta=dict(meta, auto_name=True)))
            updated += 1
    return len(new_rows) + updated


def set_pins(key: str, model_ids: list) -> None:
    """Make the hub favorites the portal's default pinned models."""
    config = api(key, "GET", "/api/v1/configs/models")
    config["DEFAULT_PINNED_MODELS"] = ",".join(model_ids) or None
    api(key, "POST", "/api/v1/configs/models", config)


def install_guard(key: str, providers) -> None:
    """Upload guard.py as an active global filter, with the allowlist set to these providers."""
    prefixes = tuple(f"{p}/" for p in providers)
    source = Path(__file__).with_name("guard.py").read_text()
    source = re.sub(r"^SENSITIVE_PREFIXES = .*$", f"SENSITIVE_PREFIXES = {prefixes!r}", source, count=1, flags=re.M)
    form = {"id": GUARD_ID, "name": "Sensitive data guard", "content": source,
            "meta": {"description": "Dipasang Model Hub: blokir data rahasia ke model di luar daftar aman."}}
    try:
        current = api(key, "GET", f"/api/v1/functions/id/{GUARD_ID}")
    except urllib.error.HTTPError as err:
        if err.code not in (401, 404):
            raise
        current = None
    if current:
        if current.get("content") != source:
            api(key, "POST", f"/api/v1/functions/id/{GUARD_ID}/update", form)
    else:
        current = api(key, "POST", "/api/v1/functions/create", form) or {}
    if not current.get("is_active"):
        api(key, "POST", f"/api/v1/functions/id/{GUARD_ID}/toggle")
    if not current.get("is_global"):
        api(key, "POST", f"/api/v1/functions/id/{GUARD_ID}/toggle/global")
