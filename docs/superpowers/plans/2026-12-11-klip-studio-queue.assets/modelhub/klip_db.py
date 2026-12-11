"""Klip Studio persistence: jobs, clips and the worker task queue (stdlib sqlite3)."""
from __future__ import annotations

import json
import secrets
import shutil
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

STALE_CLAIM_S = 1800
MAX_ATTEMPTS = 3
RETENTION_DAYS = 14
REJECTED_HOURS = 24
WORKER_ONLINE_S = 60
REVIEWABLE = ("ready_for_review", "render_failed")
CLIP_COLUMNS = {"title": False, "hook": False, "caption": False, "duration": False,
                "hashtags": True, "lines": True, "clipspec": True}  # column -> stored as JSON
SCHEMA = """
create table if not exists jobs(
  id text primary key, url text not null, params text not null, rights_note text not null,
  status text not null, stage text not null default '', progress real not null default 0,
  error_code text, error_msg text, title text, created_at real not null, updated_at real not null);
create table if not exists clips(
  id text primary key, job_id text not null references jobs(id) on delete cascade,
  status text not null, clipspec text not null default '{}', title text not null default '',
  hook text not null default '', caption text not null default '', hashtags text not null default '[]',
  lines text not null default '[]', duration real not null default 0, version integer not null default 1,
  files text not null default '[]', error_msg text, reviewed_at real,
  created_at real not null, updated_at real not null);
create table if not exists tasks(
  id text primary key, kind text not null, job_id text not null, clip_id text,
  payload text not null default '{}', status text not null default 'queued',
  attempt integer not null default 0, claimed_at real, created_at real not null);
create index if not exists tasks_queue on tasks(status, created_at);
create table if not exists meta(key text primary key, value text not null);
"""


def new_id() -> str:
    return secrets.token_urlsafe(9)  # 12 characters from [A-Za-z0-9_-]


def _now(now):
    return time.time() if now is None else now


def _job_dict(row) -> dict:
    job = dict(row)
    job["params"] = json.loads(job["params"])
    return job


def _clip_dict(row) -> dict:
    clip = dict(row)
    for key in ("clipspec", "hashtags", "lines", "files"):
        clip[key] = json.loads(clip[key])
    return clip


def _queue(c, kind: str, job_id: str, clip_id, payload: dict, now: float) -> None:
    c.execute("insert into tasks(id, kind, job_id, clip_id, payload, created_at) values(?,?,?,?,?,?)",
              (new_id(), kind, job_id, clip_id, json.dumps(payload), now))


def _fail(c, task, code: str, msg: str, now: float) -> None:
    c.execute("update tasks set status='failed' where id=?", (task["id"],))
    if task["kind"] == "process":
        c.execute("update jobs set status='failed', stage='', error_code=?, error_msg=?, updated_at=? where id=?",
                  (code, msg, now, task["job_id"]))
    else:
        c.execute("update clips set status='render_failed', error_msg=?, updated_at=? where id=?",
                  (msg, now, task["clip_id"]))


def _apply_meta(c, clip_id: str, meta: dict, now: float) -> None:
    for column, as_json in CLIP_COLUMNS.items():  # column names come from this fixed map, never from input
        if column in meta:
            value = json.dumps(meta[column]) if as_json else meta[column]
            c.execute("update clips set %s=?, updated_at=? where id=?" % column, (value, now, clip_id))


def _finish_process(c, task, now: float) -> None:
    ready = 0
    for clip in c.execute("select id, files from clips where job_id=? and status='rendering'",
                          (task["job_id"],)).fetchall():
        if "preview.mp4" in json.loads(clip["files"]):
            c.execute("update clips set status='ready_for_review', updated_at=? where id=?", (now, clip["id"]))
            ready += 1
        else:
            c.execute("delete from clips where id=?", (clip["id"],))
    if ready:
        c.execute("update jobs set status='ready_for_review', stage='', progress=1, updated_at=? where id=?",
                  (now, task["job_id"]))
    else:
        c.execute("update jobs set status='failed', stage='', error_code='no_clips', "
                  "error_msg='tidak ada klip yang berhasil dirender', updated_at=? where id=?", (now, task["job_id"]))


def _finish_clip_task(c, task, now: float) -> None:
    if json.loads(task["payload"]).get("final"):
        return  # the clip was already 'approved' when its final render was queued
    c.execute("update clips set status='ready_for_review', error_msg=null, updated_at=? "
              "where id=? and status in ('editing','regenerating')", (now, task["clip_id"]))


class Db:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def conn(self):
        c = sqlite3.connect(str(self.path), timeout=15, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("pragma journal_mode=wal")
        c.execute("pragma foreign_keys=on")
        try:
            yield c
        finally:
            c.close()

    # jobs and clips (browser side)

    def create_job(self, params: dict, now=None) -> str:
        now = _now(now)
        job_id = new_id()
        with self.conn() as c:
            c.execute("begin")
            c.execute("insert into jobs(id, url, params, rights_note, status, created_at, updated_at) "
                      "values(?,?,?,?,?,?,?)",
                      (job_id, params["url"], json.dumps(params), params["rights_note"], "queued", now, now))
            _queue(c, "process", job_id, None, {}, now)
            c.execute("commit")
        return job_id

    def count_active_jobs(self) -> int:
        with self.conn() as c:
            return c.execute("select count(*) from jobs where status not in ('ready_for_review','failed')").fetchone()[0]

    def get_job(self, job_id: str):
        with self.conn() as c:
            row = c.execute("select * from jobs where id=?", (job_id,)).fetchone()
            if row is None:
                return None
            job = _job_dict(row)
            job["clips"] = [_clip_dict(r) for r in
                            c.execute("select * from clips where job_id=? order by created_at, id", (job_id,))]
            return job

    def list_jobs(self, limit: int = 50) -> list:
        with self.conn() as c:
            jobs = [_job_dict(r) for r in c.execute("select * from jobs order by created_at desc limit ?", (limit,))]
            for job in jobs:
                job["clips"] = [_clip_dict(r) for r in
                                c.execute("select * from clips where job_id=? order by created_at, id", (job["id"],))]
            return jobs

    def get_clip(self, clip_id: str):
        with self.conn() as c:
            row = c.execute("select * from clips where id=?", (clip_id,)).fetchone()
            return _clip_dict(row) if row else None

    def get_task(self, task_id: str):
        with self.conn() as c:
            row = c.execute("select * from tasks where id=?", (task_id,)).fetchone()
            if row is None:
                return None
            task = dict(row)
            task["payload"] = json.loads(task["payload"])
            return task

    def review(self, clip_id: str, parsed: dict, now=None) -> dict:
        """Apply approve / reject / regenerate / edit. KeyError: unknown clip. ValueError: not allowed now."""
        now = _now(now)
        action = parsed["action"]
        with self.conn() as c:
            c.execute("begin immediate")
            clip = c.execute("select * from clips where id=?", (clip_id,)).fetchone()
            if clip is None:
                raise KeyError(clip_id)
            status = clip["status"]
            allowed = {"approve": REVIEWABLE, "regenerate": REVIEWABLE, "edit": REVIEWABLE + ("approved",)}.get(action)
            # reject has no allow-list: any clip can be rejected once
            if (status == "rejected") if allowed is None else (status not in allowed):
                raise ValueError("klip berstatus %s, aksi %s tidak bisa dilakukan" % (status, action))
            if action == "approve":
                c.execute("update clips set status='approved', reviewed_at=?, updated_at=? where id=?",
                          (now, now, clip_id))
                _queue(c, "render", clip["job_id"], clip_id, {"final": True, "version": clip["version"]}, now)
            elif action == "regenerate":
                c.execute("update clips set status='regenerating', updated_at=? where id=?", (now, clip_id))
                _queue(c, "regenerate", clip["job_id"], clip_id, {}, now)
            elif action == "reject":
                c.execute("update clips set status='rejected', reviewed_at=?, updated_at=? where id=?",
                          (now, now, clip_id))
            else:
                self._edit(c, clip, parsed["edit"], now)
            row = c.execute("select * from clips where id=?", (clip_id,)).fetchone()
            c.execute("commit")
            return _clip_dict(row)

    @staticmethod
    def _edit(c, clip, edit: dict, now: float) -> None:
        lines = json.loads(clip["lines"])
        if "lines" in edit:
            texts = {line["id"]: line["text"] for line in edit["lines"]}
            unknown = set(texts) - {line["id"] for line in lines}
            if unknown:
                raise ValueError("baris subtitle tidak dikenal: " + ", ".join(sorted(unknown)))
            lines = [dict(line, text=texts.get(line["id"], line["text"])) for line in lines]
        version = clip["version"] + 1
        files = [name for name in json.loads(clip["files"]) if name != "final.mp4"]
        c.execute("update clips set status='editing', version=?, files=?, lines=?, hook=?, caption=?, hashtags=?, "
                  "updated_at=? where id=?",
                  (version, json.dumps(files), json.dumps(lines), edit.get("hook", clip["hook"]),
                   edit.get("caption", clip["caption"]),
                   json.dumps(edit["hashtags"]) if "hashtags" in edit else clip["hashtags"], now, clip["id"]))
        _queue(c, "render", clip["job_id"], clip["id"], {"final": False, "version": version, "edit": edit}, now)

    # worker side

    def touch_worker(self, now=None) -> None:
        with self.conn() as c:
            c.execute("insert into meta(key, value) values('worker_seen', ?) "
                      "on conflict(key) do update set value=excluded.value", (str(_now(now)),))

    def worker_seen(self):
        with self.conn() as c:
            row = c.execute("select value from meta where key='worker_seen'").fetchone()
            return float(row["value"]) if row else None

    def claim_task(self, now=None):
        """Atomically hand the oldest queued task to one worker; abandoned claims are requeued or failed."""
        now = _now(now)
        with self.conn() as c:
            c.execute("begin immediate")
            cutoff = now - STALE_CLAIM_S
            c.execute("update tasks set status='queued' where status='claimed' and claimed_at < ? and attempt < ?",
                      (cutoff, MAX_ATTEMPTS))
            for stale in c.execute("select * from tasks where status='claimed' and claimed_at < ?",
                                   (cutoff,)).fetchall():
                _fail(c, stale, "worker_timeout", "worker tidak menyelesaikan tugas", now)
            task = c.execute("select * from tasks where status='queued' order by created_at, id limit 1").fetchone()
            if task is None:
                c.execute("commit")
                return None
            c.execute("update tasks set status='claimed', claimed_at=?, attempt=attempt+1 where id=?",
                      (now, task["id"]))
            view = {"id": task["id"], "kind": task["kind"], "job_id": task["job_id"], "clip_id": task["clip_id"],
                    "attempt": task["attempt"] + 1, "payload": json.loads(task["payload"])}
            job = c.execute("select url, params from jobs where id=?", (task["job_id"],)).fetchone()
            view["job"] = {"url": job["url"], "params": json.loads(job["params"])}
            if task["clip_id"]:
                view["clip"] = _clip_dict(c.execute("select * from clips where id=?", (task["clip_id"],)).fetchone())
            c.execute("commit")
            return view

    def progress(self, task_id: str, stage: str, progress: float, title=None, now=None) -> bool:
        now = _now(now)
        with self.conn() as c:
            task = c.execute("select * from tasks where id=? and status='claimed'", (task_id,)).fetchone()
            if task is None:
                return False
            if task["kind"] == "process":
                c.execute("update jobs set status=?, stage=?, progress=?, title=coalesce(?, title), updated_at=? "
                          "where id=?", (stage, stage, min(1.0, max(0.0, progress)), title, now, task["job_id"]))
            return True

    def add_clip(self, task_id: str, meta: dict, now=None) -> str:
        now = _now(now)
        with self.conn() as c:
            c.execute("begin immediate")
            task = c.execute("select * from tasks where id=? and status='claimed' and kind='process'",
                             (task_id,)).fetchone()
            if task is None:
                raise KeyError(task_id)
            clip_id = new_id()
            c.execute("insert into clips(id, job_id, status, created_at, updated_at) values(?,?,?,?,?)",
                      (clip_id, task["job_id"], "rendering", now, now))
            _apply_meta(c, clip_id, meta, now)
            c.execute("commit")
            return clip_id

    def mark_file(self, clip_id: str, name: str) -> None:
        with self.conn() as c:
            c.execute("begin immediate")
            row = c.execute("select files from clips where id=?", (clip_id,)).fetchone()
            if row is None:
                raise KeyError(clip_id)
            files = json.loads(row["files"])
            if name not in files:
                c.execute("update clips set files=? where id=?", (json.dumps(files + [name]), clip_id))
            c.execute("commit")

    def complete_task(self, task_id: str, updates: dict, now=None) -> None:
        now = _now(now)
        with self.conn() as c:
            c.execute("begin immediate")
            task = c.execute("select * from tasks where id=? and status='claimed'", (task_id,)).fetchone()
            if task is None:
                raise KeyError(task_id)
            for clip_id, meta in updates.items():
                if c.execute("select 1 from clips where id=? and job_id=?", (clip_id, task["job_id"])).fetchone():
                    _apply_meta(c, clip_id, meta, now)
            (_finish_process if task["kind"] == "process" else _finish_clip_task)(c, task, now)
            c.execute("update tasks set status='done' where id=?", (task_id,))
            c.execute("commit")

    def fail_task(self, task_id: str, code: str, msg: str, now=None) -> None:
        now = _now(now)
        with self.conn() as c:
            c.execute("begin immediate")
            task = c.execute("select * from tasks where id=? and status='claimed'", (task_id,)).fetchone()
            if task is None:
                raise KeyError(task_id)
            _fail(c, task, code, msg, now)
            c.execute("commit")

    # housekeeping

    def cleanup(self, media_root, now=None) -> int:
        """Drop rejected clips after a day and whole jobs after two weeks, files included."""
        now = _now(now)
        media_root = Path(media_root)
        removed = 0
        with self.conn() as c:
            for row in c.execute("select id, job_id from clips where status='rejected' and reviewed_at < ?",
                                 (now - REJECTED_HOURS * 3600,)).fetchall():
                shutil.rmtree(str(media_root / row["job_id"] / row["id"]), ignore_errors=True)
                c.execute("delete from clips where id=?", (row["id"],))
                removed += 1
            for row in c.execute("select id from jobs where created_at < ?",
                                 (now - RETENTION_DAYS * 86400,)).fetchall():
                shutil.rmtree(str(media_root / row["id"]), ignore_errors=True)
                c.execute("delete from tasks where job_id=?", (row["id"],))
                c.execute("delete from jobs where id=?", (row["id"],))
                removed += 1
        return removed
