"""Media studio: the server only relays image requests to 9Router; every edit
(crop, filters, drawing, text) happens in the browser, so the VPS keeps no
images and does no pixel work.
"""
from __future__ import annotations

import os
import re

# image models 9Router can serve here; both accept an input image, which turns a request into an AI revision
MODELS = tuple(m for m in os.environ.get(
    "MODELHUB_STUDIO_MODELS", "ag/gemini-3.1-flash-image,cx/gpt-image-2").split(",") if m)
SIZES = ("1024x1024", "1536x1024", "1024x1536")
MAX_BODY = 12_000_000  # one base64 PNG of the canvas plus the prompt
MAX_PROMPT = 4000
DATA_URL = re.compile(r"data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+")


def image_request(body: dict) -> dict:
    """Turn a studio request into a 9Router /images/generations body, or raise ValueError."""
    if not isinstance(body, dict):
        raise ValueError("body harus objek JSON")
    model = body.get("model")
    if model not in MODELS:
        raise ValueError(f"model harus salah satu dari: {', '.join(MODELS)}")
    prompt = body.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("prompt kosong")
    if len(prompt) > MAX_PROMPT:
        raise ValueError(f"prompt maksimal {MAX_PROMPT} karakter")
    size = body.get("size", SIZES[0])
    if size not in SIZES:
        raise ValueError(f"size harus salah satu dari: {', '.join(SIZES)}")
    request = {"model": model, "prompt": prompt.strip(), "n": 1, "size": size}
    image = body.get("image")
    if image is not None:
        if not isinstance(image, str) or not DATA_URL.fullmatch(image):
            raise ValueError("image harus data URL PNG/JPEG/WebP")
        request["image"] = image
    return request


def first_image(response: dict) -> str:
    """Pull the first image out of a 9Router reply as a data URL, or raise ValueError."""
    for item in response.get("data") or []:
        if item.get("b64_json"):
            return "data:image/png;base64," + item["b64_json"]
        if str(item.get("url", "")).startswith("data:image/"):
            return item["url"]
    note = next((i.get("revised_prompt") for i in response.get("data") or [] if i.get("revised_prompt")), "")
    raise ValueError("model tidak mengembalikan gambar" + (f": {note[:200]}" if note else ""))
