"""Daily health check: one tiny prompt to every 9Router chat model.

Results go to health.json, which the hub shows on each card. With OWUI_API_KEY set,
failing models are hidden from the chat portal and come back once they pass again.
If most models fail at once (9Router down, network), the portal is left alone.

Run: python3 -m modelhub.health
"""
from __future__ import annotations

import json
import logging
import os
import sys
import time
import urllib.error

from digest import load_env, model_config
from modelhub import owui, rank, store
from modelhub.server import catalog, router

log = logging.getLogger("modelhub.health")

PROMPT = "Reply with the single word OK."
TIMEOUT = 90
PAUSE = 1.5  # seconds between models, gentle on provider rate limits
MIN_HEALTHY_SHARE = 0.3


def probe(cfg: dict, model_id: str) -> dict:
    body = {"model": model_id, "messages": [{"role": "user", "content": PROMPT}], "max_tokens": 32, "stream": False}
    start = time.monotonic()
    try:
        with router(cfg, "/chat/completions", body, timeout=TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        if data.get("error"):
            raise ValueError(str(data["error"]))
        if not data.get("choices"):
            raise ValueError("respons tanpa choices")
    except urllib.error.HTTPError as err:
        return {"ok": False, "error": f"HTTP {err.code}: {err.read().decode('utf-8', 'replace')}"[:240]}
    except (OSError, ValueError) as err:
        return {"ok": False, "error": (str(err) or type(err).__name__)[:240]}
    return {"ok": True, "ms": int((time.monotonic() - start) * 1000)}


def run(cfg: dict, models: list, key: str = "", pause: float = PAUSE) -> dict:
    results = {}
    for model in models:
        if model["chat"]:
            results[model["id"]] = dict(probe(cfg, model["id"]), at=int(time.time()))
            time.sleep(pause)
    store.save("health.json", {"checked_at": int(time.time()), "results": results})
    sync_portal(results, key)
    return results


def recheck(cfg: dict, model_ids: list, key: str = "", pause: float = PAUSE, progress=None) -> dict:
    """Probe only these models (e.g. after a provider re-login) and merge them into health.json."""
    fresh = {}
    for i, model_id in enumerate(model_ids):
        fresh[model_id] = dict(probe(cfg, model_id), at=int(time.time()))
        if progress:
            progress(i + 1)
        if i + 1 < len(model_ids):
            time.sleep(pause)
    health = store.load("health.json", {})
    results = dict(health.get("results", {}), **fresh)
    store.save("health.json", dict(health, results=results))
    log.info("recheck: %d/%d ok", sum(r["ok"] for r in fresh.values()), len(fresh))
    sync_portal(results, key)
    return fresh


def sync_portal(results: dict, key: str) -> None:
    ok = sum(r["ok"] for r in results.values())
    log.info("%d/%d chat models ok", ok, len(results))
    if not key:
        log.info("OWUI_API_KEY not set, portal sync skipped")
    elif ok < MIN_HEALTHY_SHARE * len(results):
        log.warning("only %d/%d ok, looks like an outage; portal sync skipped", ok, len(results))
    else:
        failing = {model_id for model_id, r in results.items() if not r["ok"]}
        managed = owui.sync_hidden(key, failing, store.load("owui.json", {}))
        store.save("owui.json", managed)
        log.info("portal: %d models hidden", len(managed["created"]) + len(managed["toggled"]))
    if key:
        try:
            log.info("portal: %d model names updated", owui.sync_names(key))
        except Exception:
            log.exception("portal name sync failed")


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    if os.environ.get("AA_API_KEY"):
        try:
            log.info("%d scored models from Artificial Analysis", rank.refresh(os.environ["AA_API_KEY"]))
        except Exception:
            log.exception("Artificial Analysis refresh failed, keeping the previous scores")
    cfg = model_config(load_env())
    run(cfg, catalog(cfg), os.environ.get("OWUI_API_KEY", ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
