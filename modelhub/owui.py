"""Open WebUI admin calls: hide models that fail the health check, pin favorites.

Needs OWUI_API_KEY (an admin API key, Settings > Account > API keys). Only models
this module hid itself are ever restored, so manual edits in Open WebUI are kept.
"""
from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

OWUI_URL = os.environ.get("OWUI_URL", "http://127.0.0.1:3010")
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


def set_pins(key: str, model_ids: list) -> None:
    """Make the hub favorites the portal's default pinned models."""
    config = api(key, "GET", "/api/v1/configs/models")
    config["DEFAULT_PINNED_MODELS"] = ",".join(model_ids) or None
    api(key, "POST", "/api/v1/configs/models", config)
