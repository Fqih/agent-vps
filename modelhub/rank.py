"""Intelligence scores from Artificial Analysis (free Data API), matched to 9Router model ids.

Data: Artificial Analysis Intelligence Index, https://artificialanalysis.ai/ (attribution required
wherever it is shown). Refreshed once a day by the health timer: 4 requests of the 100/day free quota.

Run: python3 -m modelhub.rank   (refresh now)
"""
from __future__ import annotations

import json
import logging
import os
import re
import sys
import time
import urllib.request

from modelhub import store
from modelhub.evalset import ITEMS

log = logging.getLogger("modelhub.rank")

AA_URL = "https://artificialanalysis.ai/api/v2/language/models/free"
MAX_PAGES = 10
EFFORT = re.compile(r"-(minimal|low|medium|high|xhigh|max)$")
NOISE = re.compile(r"(:free|:cloud|\[1m\]|-free|-review|-highspeed|-\d{4}-\d{2}-\d{2}|-\d{8})$")
TIERS = [("S", 0.85), ("A", 0.70), ("B", 0.50), ("C", 0.30), ("D", 0.0)]  # share of the best score


def fetch(key: str) -> dict:
    scores, page = {}, 1
    while page <= MAX_PAGES:
        req = urllib.request.Request(f"{AA_URL}?page={page}", headers={"x-api-key": key})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        for row in data["data"]:
            score = (row.get("evaluations") or {}).get("artificial_analysis_intelligence_index")
            if score is not None:
                scores[row["slug"]] = {"score": score, "name": row["name"],
                                       "creator": (row.get("model_creator") or {}).get("name")}
        if not data.get("pagination", {}).get("has_more"):
            break
        page += 1
    return {"fetched_at": int(time.time()), "version": data.get("intelligence_index_version"), "scores": scores}


def refresh(key: str) -> int:
    data = fetch(key)
    if not data["scores"]:
        raise ValueError("Artificial Analysis returned no scores")
    store.save("aa.json", data)
    return len(data["scores"])


def normalize(model_id: str) -> str:
    name = model_id.rsplit("/", 1)[-1].lower()
    while NOISE.search(name):
        name = NOISE.sub("", name)
    return name.replace(".", "-").replace(":", "-")


def match(model_id: str, scores: dict, manual: dict) -> dict | None:
    """Score for one 9Router id: manual map, exact slug, dated slug, then the base model (approx)."""
    if model_id in manual and manual[model_id] in scores:
        return dict(scores[manual[model_id]], slug=manual[model_id], approx=False)
    name = normalize(model_id)
    for candidate in (name, "kimi-" + name, "nvidia-" + name):
        if candidate in scores:
            return dict(scores[candidate], slug=candidate, approx=False)
        dated = [s for s in scores if re.fullmatch(re.escape(candidate) + r"-\d{4}", s)]
        if len(dated) == 1:
            return dict(scores[dated[0]], slug=dated[0], approx=False)
    base = EFFORT.sub("", name)
    if base != name and base in scores:
        return dict(scores[base], slug=base, approx=True)
    return None


def tier(score: float | None, best: float) -> str:
    if score is None or not best:
        return "?"
    return next(label for label, share in TIERS if score >= share * best)


def annotate(models: list) -> tuple:
    """Add `aa` ({score, slug, name, approx, tier, share}) and `arka` ({score, correct, total, at, tier, share})
    to each model. Each source is tiered against its own best score; `share` (score / best) lets the UI
    sort a mixed list without comparing the two scales. Returns (models, meta)."""
    data = store.load("aa.json", {})
    scores, manual = data.get("scores", {}), store.load("aa-map.json", {})
    evals = store.load("arka-eval.json", {})
    matched = {m["id"]: match(m["id"], scores, manual) for m in models}
    best = max((a["score"] for a in matched.values() if a), default=0)
    best_arka = max((evals[m["id"]]["score"] for m in models if m["id"] in evals), default=0)

    def rated(entry, top):
        return dict(entry, tier=tier(entry["score"], top), share=round(entry["score"] / top, 3) if top else 0)

    out = [dict(m, aa=rated(matched[m["id"]], best) if matched[m["id"]] else None,
                arka=rated(evals[m["id"]], best_arka) if m["id"] in evals else None) for m in models]
    return out, {"fetched_at": data.get("fetched_at"), "version": data.get("version"), "arka_items": len(ITEMS)}


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    key = os.environ.get("AA_API_KEY", "")
    if not key:
        log.error("AA_API_KEY not set")
        return 1
    log.info("%d scored models from Artificial Analysis", refresh(key))
    return 0


if __name__ == "__main__":
    sys.exit(main())
