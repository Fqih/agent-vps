"""Klip Studio HTTP routes: browser API, media streaming and the worker API.

Browser routes sit behind the hub's Host check. Worker routes need
`Authorization: Bearer $KLIP_WORKER_TOKEN` and are only reachable over the tailnet.
"""
from __future__ import annotations

import hmac
import logging
import math
import os
import re
import shutil
import threading
import time
from pathlib import Path

from modelhub import klip, klip_db, store

log = logging.getLogger("modelhub.klip")
MAX_UPLOAD = 300 * 1024 * 1024
MAX_CLIP_BODY = 1_000_000
MAX_ACTIVE_JOBS = 20
CHUNK = 1024 * 1024
LOW_DISK_BYTES = 5 * 1024 ** 3
MIN_UPLOAD_DISK_BYTES = 1024 ** 3
_state = {"db": None, "media": None}
_BAD = object()  # _body already sent the error reply
_inflight = {"bytes": 0}
_inflight_lock = threading.Lock()
_cleaned_uploads = 0


def configure(db_path=None, media_dir=None) -> None:
    _state["media"] = Path(media_dir or store.STATE_DIR / "klip")
    _state["media"].mkdir(parents=True, exist_ok=True)
    _state["db"] = klip_db.Db(db_path or store.STATE_DIR / "klip.sqlite")


def db() -> klip_db.Db:
    if _state["db"] is None:
        configure()
    return _state["db"]


def media() -> Path:
    db()
    return _state["media"]


def owns(path: str) -> bool:
    return path.split("?", 1)[0].startswith(("/api/klip/", "/media/klip/"))


def _body(h, limit: int = 200_000):
    """Parsed JSON object, or _BAD after an error reply has been sent."""
    try:
        body = h.read_json(limit)
    except PermissionError as err:
        h.send_json(415, {"error": str(err)})
        return _BAD
    except OverflowError as err:
        h.send_json(413, {"error": str(err)})
        return _BAD
    except ValueError:
        h.send_json(400, {"error": "body bukan JSON yang valid"})
        return _BAD
    if not isinstance(body, dict):
        h.send_json(400, {"error": "body harus objek JSON"})
        return _BAD
    return body


def clip_view(clip: dict) -> dict:
    out = {key: clip[key] for key in ("id", "job_id", "status", "title", "hook", "caption", "hashtags", "lines",
                                      "duration", "version", "error_msg")}
    out["files"] = {name: "/media/klip/%s/%s?v=%d" % (clip["id"], name, clip["version"]) for name in clip["files"]}
    return out


def job_view(job: dict) -> dict:
    out = {key: job[key] for key in ("id", "url", "title", "status", "stage", "progress", "error_code", "error_msg",
                                     "created_at", "updated_at")}
    out["params"] = {key: job["params"][key] for key in ("count", "min_s", "max_s", "preset")}
    out["rights_note"] = job["rights_note"]
    out["clips"] = [clip_view(c) for c in job["clips"]]
    return out


# [part:browser]

def jobs_list(h, match, query: str) -> None:
    seen = db().worker_seen()
    free = shutil.disk_usage(str(media())).free
    h.send_json(200, {
        "jobs": [job_view(j) for j in db().list_jobs()],
        "worker": {"online": seen is not None and time.time() - seen <= klip_db.WORKER_ONLINE_S, "last_seen": seen},
        "disk_free_gb": round(free / 1024 ** 3, 1), "low_disk": free < LOW_DISK_BYTES})


def jobs_create(h, match, query: str) -> None:
    body = _body(h)
    if body is _BAD:
        return
    try:
        params = klip.parse_job(body)
    except ValueError as err:
        return h.send_json(400, {"error": str(err)})
    job_id = db().create_job(params, cap=MAX_ACTIVE_JOBS)
    if job_id is None:
        return h.send_json(429, {"error": "antrean penuh (maks %d job aktif)" % MAX_ACTIVE_JOBS})
    h.send_json(201, {"id": job_id})


def jobs_retry(h, match, query: str) -> None:
    if _body(h) is _BAD:
        return
    result = db().retry_job(match.group("id"), cap=MAX_ACTIVE_JOBS)
    if result is None:
        return h.send_json(429, {"error": "antrean penuh (maks %d job aktif)" % MAX_ACTIVE_JOBS})
    if db().get_job(match.group("id")) is None:
        return h.send_json(404, {"error": "job tidak ditemukan"})
    if not result:
        return h.send_json(409, {"error": "hanya job gagal yang bisa diulang"})
    h.send_json(200, {"ok": True})


def jobs_get(h, match, query: str) -> None:
    job = db().get_job(match.group("id"))
    if job is None:
        return h.send_json(404, {"error": "job tidak ditemukan"})
    h.send_json(200, job_view(job))


def clip_review(h, match, query: str) -> None:
    body = _body(h)
    if body is _BAD:
        return
    try:
        clip = db().review(match.group("id"), klip.parse_review(body))
    except KeyError:
        return h.send_json(404, {"error": "klip tidak ditemukan"})
    except klip_db.Conflict as err:
        return h.send_json(409, {"error": str(err)})
    except ValueError as err:
        return h.send_json(400, {"error": str(err)})
    h.send_json(200, {"clip": clip_view(clip)})


def media_get(h, match, query: str) -> None:
    clip_id, name = match.group("id"), match.group("name")
    clip = db().get_clip(clip_id)
    if clip is None or name not in klip.FILES or name not in clip["files"] or clip["status"] == "rejected":
        return h.send_json(404, {"error": "file tidak ditemukan"})
    try:
        handle = open(str(media() / clip["job_id"] / clip_id / name), "rb")
    except OSError:
        return h.send_json(404, {"error": "file tidak ditemukan"})
    with handle:
        download = None
        if "download=1" in query.split("&"):
            download = "%s-%s" % (klip.slug(clip["title"]), name)
        send_file(h, handle, klip.FILE_TYPES[name.rsplit(".", 1)[1]], download)


def send_file(h, handle, kind: str, download=None) -> None:
    size = os.fstat(handle.fileno()).st_size  # same descriptor we stream from, so headers match the bytes
    try:
        span = klip.parse_range(h.headers.get("Range"), size)
    except ValueError:
        h.send_response(416)
        h.send_header("Content-Range", "bytes */%d" % size)
        h.send_header("Content-Length", "0")
        h.end_headers()
        return
    start, end = span if span else (0, size - 1)
    h.send_response(206 if span else 200)
    h.send_header("Content-Type", kind)
    h.send_header("X-Content-Type-Options", "nosniff")
    h.send_header("Accept-Ranges", "bytes")
    h.send_header("Content-Length", str(max(0, end - start + 1)))
    if span:
        h.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
    h.send_header("Cache-Control", "no-store")
    if download:
        h.send_header("Content-Disposition", 'attachment; filename="%s"' % download)
    h.end_headers()
    if size == 0:
        return
    try:
        handle.seek(start)
        left = end - start + 1
        while left > 0:
            chunk = handle.read(min(CHUNK, left))
            if not chunk:
                break
            h.wfile.write(chunk)
            left -= len(chunk)
    except (BrokenPipeError, ConnectionResetError, TimeoutError):
        log.info("client closed the media stream")


ID = r"(?P<id>[A-Za-z0-9_-]{6,40})"
BROWSER = (
    ("GET", re.compile(r"/api/klip/jobs"), jobs_list),
    ("POST", re.compile(r"/api/klip/jobs"), jobs_create),
    ("POST", re.compile(r"/api/klip/jobs/" + ID + "/retry"), jobs_retry),
    ("GET", re.compile(r"/api/klip/jobs/" + ID), jobs_get),
    ("POST", re.compile(r"/api/klip/clips/" + ID + "/review"), clip_review),
    ("GET", re.compile(r"/media/klip/" + ID + r"/(?P<name>[a-z0-9.]{1,20})"), media_get),
)
WORKER = ()  # filled in by the worker task
# [/part:browser]
# [part:worker]


def w_claim(h, match, query: str) -> None:
    if _body(h) is _BAD:
        return
    h.send_json(200, {"task": db().claim_task()})


def _lease(body):
    lease = body.get("lease")
    return lease if isinstance(lease, str) else ""


def w_progress(h, match, query: str) -> None:
    body = _body(h)
    if body is _BAD:
        return
    stage, fraction, title = (body.get("stage"), body.get("progress"), body.get("title"))
    if (stage not in klip.STAGES or isinstance(fraction, bool) or not isinstance(fraction, (int, float))
            or not math.isfinite(fraction) or not 0 <= fraction <= 1 or not (title is None or (isinstance(title, str) and 0 < len(title) <= klip.MAX_TITLE))):
        return h.send_json(400, {"error": "stage, progress (0-1) atau title tidak valid"})
    if not db().progress(match.group("id"), _lease(body), stage, float(fraction), title):
        return h.send_json(404, {"error": "tugas tidak aktif atau lease salah"})
    h.send_json(200, {"ok": True})


def w_add_clip(h, match, query: str) -> None:
    body = _body(h, MAX_CLIP_BODY)
    if body is _BAD:
        return
    try:
        clip_id = db().add_clip(match.group("id"), _lease(body), klip.parse_clip_meta(body))
    except ValueError as err:
        return h.send_json(400, {"error": str(err)})
    except KeyError:
        return h.send_json(404, {"error": "tugas process tidak aktif atau lease salah"})
    h.send_json(201, {"id": clip_id})


def w_complete(h, match, query: str) -> None:
    body = _body(h, MAX_CLIP_BODY)
    if body is _BAD:
        return
    try:
        items = body.get("clips", [])
        if not isinstance(items, list) or not all(isinstance(i, dict) and klip.valid_id(i.get("id")) for i in items):
            raise ValueError("clips harus daftar objek dengan id")
        updates = {item["id"]: klip.parse_clip_meta(item) for item in items}
        db().complete_task(match.group("id"), _lease(body), updates)
    except ValueError as err:
        return h.send_json(400, {"error": str(err)})
    except KeyError:
        return h.send_json(404, {"error": "tugas tidak aktif atau lease salah"})
    h.send_json(200, {"ok": True})


def w_fail(h, match, query: str) -> None:
    body = _body(h)
    if body is _BAD:
        return
    code, msg = body.get("code"), body.get("msg")
    if not (isinstance(code, str) and re.fullmatch(r"[a-z0-9_]{1,40}", code) and isinstance(msg, str)):
        return h.send_json(400, {"error": "code (a-z0-9_) dan msg wajib teks"})
    try:
        db().fail_task(match.group("id"), _lease(body), code, msg[:500])
    except KeyError:
        return h.send_json(404, {"error": "tugas tidak aktif atau lease salah"})
    h.send_json(200, {"ok": True})


def _discard(path: Path) -> None:
    global _cleaned_uploads
    try:
        path.unlink()
    except OSError:
        pass
    _cleaned_uploads += 1


def receive(h, dest: Path, size: int) -> Path:
    """Stream the request body into a request-unique temp file next to dest; the caller moves it into place."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name("%s.%s.part" % (dest.name, klip_db.new_id()))
    try:
        with open(str(tmp), "wb") as f:
            left = size
            while left > 0:
                chunk = h.rfile.read(min(CHUNK, left))
                if not chunk:
                    raise ConnectionError("upload terputus")
                f.write(chunk)
                left -= len(chunk)
    except BaseException:
        _discard(tmp)
        raise
    return tmp


def w_upload(h, match, query: str) -> None:
    clip_id, name = match.group("id"), match.group("name")
    task_id, lease = h.headers.get("X-Klip-Task") or "", h.headers.get("X-Klip-Lease") or ""
    clip = db().get_clip(clip_id)
    if (clip is None or name not in klip.FILES or clip["status"] == "rejected"
            or not db().upload_ok(task_id, lease, clip_id)):
        return h.send_json(404, {"error": "klip, nama file atau lease tidak dikenal"})
    try:
        size = int(h.headers.get("Content-Length") or 0)
    except ValueError:
        return h.send_json(400, {"error": "Content-Length tidak valid"})
    if not 0 < size <= MAX_UPLOAD:
        return h.send_json(413, {"error": "ukuran file harus 1 byte sampai %d MB" % (MAX_UPLOAD // 1024 // 1024)})
    with _inflight_lock:  # concurrent uploads share one free-space budget
        free = shutil.disk_usage(str(media())).free - _inflight["bytes"]
        if free - size < MIN_UPLOAD_DISK_BYTES:
            return h.send_json(507, {"error": "disk VPS hampir penuh"})
        _inflight["bytes"] += size
    dest = media() / clip["job_id"] / clip_id / name
    try:
        tmp = receive(h, dest, size)
    except (ConnectionError, TimeoutError) as err:
        return log.warning("upload %s/%s terputus: %s", clip_id, name, err)  # the client is gone, nobody to answer
    except OSError as err:
        log.error("upload %s/%s gagal menulis: %s", clip_id, name, err)
        return h.send_json(507, {"error": "gagal menulis file di VPS"})
    finally:
        with _inflight_lock:
            _inflight["bytes"] -= size
    try:  # the rename happens inside the db write lock, after the lease is re-checked
        db().publish_file(task_id, lease, clip_id, name, lambda: os.replace(str(tmp), str(dest)))
    except KeyError:
        _discard(tmp)  # the clip or the claim vanished while the body was arriving; the current file is untouched
        return h.send_json(409, {"error": "klip atau claim sudah tidak berlaku"})
    except OSError as err:
        _discard(tmp)
        log.error("upload %s/%s gagal dipindah: %s", clip_id, name, err)
        return h.send_json(507, {"error": "gagal menyimpan file di VPS"})
    h.send_json(200, {"bytes": size})


WORKER = (
    ("POST", re.compile(r"/api/klip/worker/claim"), w_claim),
    ("POST", re.compile(r"/api/klip/worker/tasks/" + ID + "/progress"), w_progress),
    ("POST", re.compile(r"/api/klip/worker/tasks/" + ID + "/clips"), w_add_clip),
    ("POST", re.compile(r"/api/klip/worker/tasks/" + ID + "/complete"), w_complete),
    ("POST", re.compile(r"/api/klip/worker/tasks/" + ID + "/fail"), w_fail),
    ("PUT", re.compile(r"/api/klip/worker/clips/" + ID + r"/files/(?P<name>[a-z0-9.]{1,20})"), w_upload),
)
# [/part:worker]


def _worker_ok(h) -> bool:
    token = os.environ.get("KLIP_WORKER_TOKEN", "")
    if not token:
        h.send_json(503, {"error": "KLIP_WORKER_TOKEN belum diisi di modelhub.env"})
        return False
    given = (h.headers.get("Authorization") or "").encode("utf-8", "replace")
    if not hmac.compare_digest(given, ("Bearer " + token).encode("utf-8")):
        h.send_json(401, {"error": "token worker salah"})
        return False
    db().touch_worker()
    return True


def handle(h, method: str) -> None:
    """Dispatch one klip request; unknown routes under the klip prefixes get a 404."""
    path, _, query = h.path.partition("?")
    for table, worker in ((BROWSER, False), (WORKER, True)):
        for verb, pattern, func in table:
            match = pattern.fullmatch(path)
            if match and verb == method:
                if worker:
                    if not _worker_ok(h):
                        return
                elif not h.host_ok():
                    return h.send_json(403, {"error": "host tidak diizinkan"})
                return func(h, match, query)
    h.send_json(404, {"error": "not found"})


def cleanup_once() -> int:
    return db().cleanup(media())


def cleanup_loop(interval: int = 6 * 3600) -> None:
    while True:
        try:
            removed = cleanup_once()
            if removed:
                log.info("klip cleanup removed %d item(s)", removed)
        except Exception:
            log.exception("klip cleanup failed")
        time.sleep(interval)
