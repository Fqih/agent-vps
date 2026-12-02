"""
title: Image shrink
description: Downscales oversized chat images before they reach any model, so one big screenshot cannot break a whole chat.
"""
# Open WebUI resends every image in the history with each message, and providers reject big ones
# (GPT: over 30000 patches, Claude: over 8000 px or 5 MB). Runs as a global inlet filter after
# Open WebUI has turned file URLs into data URLs.
import base64
import binascii
import io
from functools import lru_cache

from PIL import Image, UnidentifiedImageError

MAX_SIDE = 3072
MAX_PIXELS = 6_000_000
MAX_BYTES = 3_500_000  # raw bytes; base64 adds a third, staying under Claude's 5 MB


def _encode(image: Image.Image, prefer_png: bool) -> tuple:
    if prefer_png:
        buf = io.BytesIO()
        image.save(buf, "PNG", optimize=True)
        if buf.tell() <= MAX_BYTES:
            return "image/png", buf.getvalue()
    flat = Image.new("RGB", image.size, "white")
    flat.paste(image, mask=image.getchannel("A") if "A" in image.getbands() else None)
    buf = io.BytesIO()
    flat.save(buf, "JPEG", quality=85, optimize=True)
    return "image/jpeg", buf.getvalue()


@lru_cache(maxsize=4)  # the same history images come back on every message
def shrink_data_url(url: str) -> str:
    """Return url unchanged if it is small enough (or not a decodable image), else a smaller data URL."""
    if not url.startswith("data:image/") or ";base64," not in url:
        return url
    header, payload = url.split(",", 1)
    try:
        raw = base64.b64decode(payload, validate=True)
        image = Image.open(io.BytesIO(raw))
        width, height = image.size
    except (binascii.Error, UnidentifiedImageError, OSError, ValueError):
        return url
    scale = min(1.0, MAX_SIDE / max(width, height), (MAX_PIXELS / (width * height)) ** 0.5)
    if scale == 1.0 and len(raw) <= MAX_BYTES:
        return url
    image = image.convert("RGBA" if "A" in image.getbands() or image.mode == "P" else "RGB")
    if scale < 1.0:
        image = image.resize((max(1, int(width * scale)), max(1, int(height * scale))), Image.LANCZOS)
    mime, data = _encode(image, prefer_png="png" in header)
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def _shrink_item(item):
    if not isinstance(item, dict) or item.get("type") not in ("image_url", "input_image"):
        return item
    value = item.get("image_url")
    if isinstance(value, str):
        return {**item, "image_url": shrink_data_url(value)}
    if isinstance(value, dict) and isinstance(value.get("url"), str):
        return {**item, "image_url": {**value, "url": shrink_data_url(value["url"])}}
    return item


class Filter:
    def inlet(self, body: dict) -> dict:
        messages = [
            {**m, "content": [_shrink_item(i) for i in m["content"]]} if isinstance(m.get("content"), list) else m
            for m in body.get("messages", [])
        ]
        return {**body, "messages": messages}
