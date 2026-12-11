"""Klip Studio: input validation and small pure helpers (no I/O)."""
from __future__ import annotations

import json
import math
import re
from urllib.parse import parse_qs, urlparse

ID_RE = re.compile(r"[A-Za-z0-9_-]{6,40}")
LOCAL_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,40}")
VIDEO_ID_RE = re.compile(r"[A-Za-z0-9_-]{11}")
TAG_RE = re.compile(r"#\w{1,49}")
RANGE_RE = re.compile(r"bytes=(\d{0,15})-(\d{0,15})")
YOUTUBE_HOSTS = ("youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be")
FILES = ("preview.mp4", "final.mp4", "thumb.jpg", "subtitles.ass", "clip.json", "caption.txt")
FILE_TYPES = {"mp4": "video/mp4", "jpg": "image/jpeg", "ass": "text/plain; charset=utf-8",
              "json": "application/json", "txt": "text/plain; charset=utf-8"}
PRESETS = ("karaoke_bold", "pop_word")
STAGES = ("fetching", "transcribing", "analyzing", "rendering")
ACTIONS = ("approve", "reject", "regenerate", "edit")
MAX_URL, MAX_NOTE, MAX_TITLE, MAX_HOOK, MAX_CAPTION, MAX_LINE = 300, 500, 200, 120, 2200, 60
MAX_LINES, MAX_TAGS, MAX_SPEC = 120, 30, 200_000


def valid_id(value) -> bool:
    return isinstance(value, str) and ID_RE.fullmatch(value) is not None


def youtube_url(value) -> str:
    """Return the canonical watch URL for a YouTube link, or raise ValueError."""
    if not isinstance(value, str):
        raise ValueError("url harus teks")
    value = value.strip()
    if not 0 < len(value) <= MAX_URL:
        raise ValueError("url kosong atau terlalu panjang")
    try:
        parts = urlparse(value)
        port = parts.port
    except ValueError:
        raise ValueError("url tidak valid")
    if (parts.scheme != "https" or parts.hostname not in YOUTUBE_HOSTS or port not in (None, 443)
            or parts.username or parts.password):
        raise ValueError("url harus https://youtube.com atau https://youtu.be")
    segments = [s for s in parts.path.split("/") if s]
    if parts.hostname == "youtu.be":
        video = segments[0] if len(segments) == 1 else ""
    elif segments == ["watch"]:
        video = (parse_qs(parts.query).get("v") or [""])[0]
    elif len(segments) == 2 and segments[0] in ("shorts", "live"):
        video = segments[1]
    else:
        video = ""
    if not VIDEO_ID_RE.fullmatch(video):
        raise ValueError("url bukan link video YouTube")
    return "https://www.youtube.com/watch?v=" + video


def _int(body: dict, key: str, default: int, low: int, high: int) -> int:
    value = body.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError("%s harus bilangan bulat %d-%d" % (key, low, high))
    return value


def parse_job(body) -> dict:
    if not isinstance(body, dict):
        raise ValueError("body harus objek JSON")
    note = body.get("rights_note")
    if not isinstance(note, str) or len(note.strip()) < 3:
        raise ValueError("rights_note wajib diisi (sumber dan izin)")
    if len(note) > MAX_NOTE:
        raise ValueError("rights_note maksimal %d karakter" % MAX_NOTE)
    preset = body.get("preset", PRESETS[0])
    if preset not in PRESETS:
        raise ValueError("preset harus salah satu dari: " + ", ".join(PRESETS))
    min_s = _int(body, "min_s", 30, 10, 120)
    max_s = _int(body, "max_s", 60, 15, 180)
    if max_s < min_s:
        raise ValueError("max_s harus >= min_s")
    return {"url": youtube_url(body.get("url")), "count": _int(body, "count", 8, 1, 20),
            "min_s": min_s, "max_s": max_s, "preset": preset, "rights_note": note.strip()}


def _text(value, label: str, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError("%s harus teks 1-%d karakter" % (label, limit))
    return value.strip()


def _tags(value) -> list:
    if (not isinstance(value, list) or len(value) > MAX_TAGS
            or not all(isinstance(t, str) and TAG_RE.fullmatch(t) for t in value)):
        raise ValueError("hashtags harus daftar maks %d tag berawalan #" % MAX_TAGS)
    return list(value)


def _finite(number) -> bool:
    return not isinstance(number, bool) and isinstance(number, (int, float)) and math.isfinite(number)


def _lines(value, times: bool) -> list:
    if not isinstance(value, list) or not 0 < len(value) <= MAX_LINES:
        raise ValueError("lines harus daftar 1-%d baris" % MAX_LINES)
    out = []
    seen = set()
    for line in value:
        if not isinstance(line, dict) or not isinstance(line.get("id"), str) or not LOCAL_ID_RE.fullmatch(line["id"]):
            raise ValueError("lines[].id tidak valid")
        if line["id"] in seen:
            raise ValueError("lines[].id harus unik")
        seen.add(line["id"])
        item = {"id": line["id"], "text": _text(line.get("text"), "lines[].text", MAX_LINE)}
        if times:
            for key in ("start", "end"):
                number = line.get(key)
                if not _finite(number) or number < 0:
                    raise ValueError("lines[].%s harus angka >= 0" % key)
                item[key] = float(number)
            if item["end"] < item["start"]:
                raise ValueError("lines[].end harus >= start")
        out.append(item)
    return out


def parse_review(body) -> dict:
    if not isinstance(body, dict) or body.get("action") not in ACTIONS:
        raise ValueError("action harus salah satu dari: " + ", ".join(ACTIONS))
    seen = {}
    if "version" in body:
        if isinstance(body["version"], bool) or not isinstance(body["version"], int) or body["version"] < 1:
            raise ValueError("version harus bilangan bulat >= 1")
        seen["version"] = body["version"]
    if body["action"] != "edit":
        return dict(seen, action=body["action"])
    edit = {}
    if "hook" in body:
        edit["hook"] = _text(body["hook"], "hook", MAX_HOOK)
    if "caption" in body:
        edit["caption"] = _text(body["caption"], "caption", MAX_CAPTION)
    if "hashtags" in body:
        edit["hashtags"] = _tags(body["hashtags"])
    if "lines" in body:
        edit["lines"] = _lines(body["lines"], times=False)
    if not edit:
        raise ValueError("edit butuh minimal satu dari: hook, caption, hashtags, lines")
    return dict(seen, action="edit", edit=edit)


def parse_clip_meta(body) -> dict:
    """Clip fields a worker may set; unknown keys (such as id) are ignored."""
    if not isinstance(body, dict):
        raise ValueError("klip harus objek JSON")
    meta = {}
    if "title" in body:
        meta["title"] = _text(body["title"], "title", MAX_TITLE)
    if "hook" in body:
        meta["hook"] = _text(body["hook"], "hook", MAX_HOOK)
    if "caption" in body:
        meta["caption"] = _text(body["caption"], "caption", MAX_CAPTION)
    if "hashtags" in body:
        meta["hashtags"] = _tags(body["hashtags"])
    if "lines" in body:
        meta["lines"] = _lines(body["lines"], times=True)
    if "duration" in body:
        seconds = body["duration"]
        if not _finite(seconds) or not 0 < seconds <= 600:
            raise ValueError("duration harus angka 0-600 detik")
        meta["duration"] = float(seconds)
    if "clipspec" in body:
        spec = body["clipspec"]
        try:
            too_big = not isinstance(spec, dict) or len(json.dumps(spec, allow_nan=False)) > MAX_SPEC
        except (ValueError, TypeError, RecursionError):
            too_big = True  # NaN/Infinity or something that is not JSON
        if too_big:
            raise ValueError("clipspec harus objek JSON yang valid maks %d byte" % MAX_SPEC)
        meta["clipspec"] = spec
    return meta


def parse_range(header, size: int):
    """(start, end) inclusive for one byte range, None to serve the whole file, ValueError if unsatisfiable."""
    if not header or size <= 0:
        return None
    match = RANGE_RE.fullmatch(header.strip())
    if not match or match.group(1) == match.group(2) == "":
        return None  # multi-range or another unit: ignoring Range is allowed, so send everything
    first, last = match.groups()
    if first == "":
        count = int(last)
        if count == 0:
            raise ValueError("range tidak terpenuhi")
        return (max(0, size - count), size - 1)
    start = int(first)
    end = size - 1 if last == "" else min(int(last), size - 1)
    if last != "" and int(last) < start:
        return None  # RFC 9110: last < first is invalid, so the header is ignored
    if start >= size:
        raise ValueError("range tidak terpenuhi")
    return (start, end)


def slug(text) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", str(text)).strip("-").lower()[:60] or "klip"
