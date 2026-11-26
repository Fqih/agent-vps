"""Run the Arka eval (modelhub/evalset.py) on healthy chat models that Artificial Analysis does not score.

Scores go to arka-eval.json; rank.annotate turns them into tiers relative to the best Arka score,
shown on the hub with an "Arka" label so they are never mixed up with AA numbers.
Gentle on quota: one request at a time with a pause, and a model is re-tested at most every 30 days.

Run: python3 -m modelhub.evals [--all] [--limit N] [model ...]
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import urllib.error

from digest import load_env, model_config
from modelhub import rank, store
from modelhub.evalset import ITEMS, grade, prompt_for
from modelhub.server import catalog, router

log = logging.getLogger("modelhub.evals")

FILE = "arka-eval.json"
TIMEOUT = 180
PAUSE = 1.0
RATE_LIMIT_WAITS = (20, 60)  # seconds to wait before each retry after a 429
MAX_TOKENS = 4096  # room for reasoning models before the ANSWER line
MAX_ERRORS = 3  # more transport errors than this and the model gets no score this round
RETEST_DAYS = 30


def ask(cfg: dict, model_id: str, prompt: str) -> str:
    body = {"model": model_id, "messages": [{"role": "user", "content": prompt}], "max_tokens": MAX_TOKENS,
            "temperature": 0, "stream": False}
    waits = list(RATE_LIMIT_WAITS)
    while True:
        try:
            with router(cfg, "/chat/completions", body, timeout=TIMEOUT) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
            return ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        except urllib.error.HTTPError as err:
            detail = err.read().decode("utf-8", "replace") if err.code == 400 else ""
            if err.code == 400 and "temperature" in detail and "temperature" in body:
                # reasoning models (GPT-5 family) reject a fixed temperature; their default is what they ship with
                body = {k: v for k, v in body.items() if k != "temperature"}
            elif err.code == 429 and waits:
                time.sleep(waits.pop(0))  # free tiers allow a few requests per minute
            else:
                raise


def evaluate(cfg: dict, model_id: str) -> dict | None:
    correct, failed, errors = 0, [], 0
    for item in ITEMS:
        try:
            ok = grade(item, ask(cfg, model_id, prompt_for(item)))
        except (urllib.error.URLError, OSError, ValueError) as err:
            log.info("%s %s: %s", model_id, item["id"], err)
            errors, ok = errors + 1, False
            if errors > MAX_ERRORS:
                return None
        correct += ok
        failed += [] if ok else [item["id"]]
        time.sleep(PAUSE)
    return {"score": round(100 * correct / len(ITEMS), 1), "correct": correct, "total": len(ITEMS),
            "failed": failed, "errors": errors, "at": int(time.time())}


def due(models: list, health: dict, done: dict, now: float | None = None, include_rated: bool = False) -> list:
    """Healthy chat models without an AA score (unless include_rated) whose Arka score is missing or stale."""
    now = now or time.time()
    scores, manual = store.load("aa.json", {}).get("scores", {}), store.load("aa-map.json", {})
    out = []
    for m in models:
        if not m["chat"] or not (health.get(m["id"]) or {}).get("ok"):
            continue
        if not include_rated and rank.match(m["id"], scores, manual):
            continue
        if m["id"] in done and now - done[m["id"]].get("at", 0) < RETEST_DAYS * 86400:
            continue
        out.append(m["id"])
    return out


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("models", nargs="*", help="model ids to test now (default: every due model)")
    parser.add_argument("--all", action="store_true", help="also test models that have an AA score")
    parser.add_argument("--limit", type=int, default=0, help="test at most N models this run")
    args = parser.parse_args()
    cfg = model_config(load_env())
    done = store.load(FILE, {})
    ids = args.models or due(catalog(cfg), store.load("health.json", {}).get("results", {}), done,
                             include_rated=args.all)
    ids = ids[:args.limit] if args.limit else ids
    log.info("testing %d models on %d items", len(ids), len(ITEMS))
    for model_id in ids:
        result = evaluate(cfg, model_id)
        if result is None:
            log.warning("%s: too many errors, no score", model_id)
            continue
        done = {**store.load(FILE, {}), model_id: result}  # reload so a parallel run is not overwritten
        store.save(FILE, done)
        log.info("%s: %s/%s (%s%%)", model_id, result["correct"], result["total"], result["score"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
