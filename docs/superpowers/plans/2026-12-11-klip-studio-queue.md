# Klip Studio Queue and UI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Studio (`modelhub`) gets a `/klip` page, a SQLite job queue and a worker API, so a laptop worker can turn a YouTube link into reviewable, post-ready clips.

**Architecture:** stdlib-only modules added to `modelhub`: `klip.py` (pure validators), `klip_db.py` (SQLite queue), `klip_routes.py` (browser API, Range media, bearer-token worker API), `klip.html`/`klip.js` (page). `server.py` only dispatches `/api/klip/*` and `/media/klip/*` to `klip_routes`. The heavy worker is Plan 2 (klipin repo) and is out of scope here.

**Tech Stack:** Python 3.8 (VPS), stdlib `http.server`, `sqlite3` 3.31, `unittest`, vanilla JS.

**Spec:** `docs/superpowers/specs/2026-12-11-klip-studio-design.md`

**Verified draft:** all code for this plan already exists and passes 75 tests locally and on the VPS (Python 3.8.10). It is stored beside this plan in `2026-12-11-klip-studio-queue.assets/`. Tasks below install it piece by piece, test first, so each reviewer gate sees one concern. Do not rewrite the code; if a test fails after copying, the copy is wrong.

## Global Constraints

- VPS runs Python 3.8: no `X | Y` at runtime, no `str.removeprefix`, no `match`; `from __future__ import annotations` in every module.
- No third-party dependencies in `modelhub`. Tests use stdlib `unittest`.
- Binds `127.0.0.1:8095`, Host guard `MODELHUB_HOSTS` applies to every browser route.
- Worker routes need `Authorization: Bearer $KLIP_WORKER_TOKEN` (constant-time compare); 503 when the token is unset, 401 on mismatch. Token is never committed or printed.
- No auto-publish (klipin ADR-005): `approved` means mp4 + caption ready for manual upload.
- `rights_note` is mandatory on every job.
- URLs canonicalised to `https://www.youtube.com/watch?v=<11-char id>`; ids match `[A-Za-z0-9_-]{6,40}`; file names come from the whitelist `klip.FILES`.
- Upload cap 300 MB per file, streamed to a `.part` temp file, renamed only when complete.
- Cleanup: rejected clips after 24 h, jobs after 14 days; UI warns when free disk is under 5 GB.
- Commit author is `Fqih <mhmdfkih21@gmail.com>`. No `Co-Authored-By` trailer and no "Generated with" line (user rule overrides any tool default).
- Pushes only through `~/.local/bin/git-push-notify`.

## Review Focus

- **Range header parsing:** `bytes=-0`, `bytes=5-2`, `bytes=0-0`, multi-range, other units, empty file. Expect 416 for unsatisfiable, whole file for ones that may be ignored. Pinned in Task 1 (`ByteRange`) and Task 4 (`Media.test_full_and_ranges`, `test_unsatisfiable_range`).
- **Path traversal:** `../`, odd file names, ids of unknown clips in both media and upload routes. Expect 404 and nothing written outside `state/klip`. Pinned in Task 4 (`test_download_and_traversal`) and Task 5 (`test_upload_rules`).
- **Parallel claims and stale workers:** six concurrent claims on one job hand out exactly one task; a claim older than 1800 s is requeued, three attempts fail with `worker_timeout`. Pinned in Task 2 (`Queue`) and Task 5 (`test_parallel_claims_hand_out_one_task`).
- **Interrupted or oversized upload:** client drops mid-body, zero bytes, over the cap, low disk. Expect no `.part` or final file left and the file not listed on the clip. Pinned in Task 5 (`test_interrupted_upload_leaves_nothing`, `test_upload_rules`).
- **HTML in titles and captions (XSS):** YouTube titles and AI text must render as text. Page builds DOM with `textContent` only; API returns raw strings. Pinned in Task 5 (`test_claim_empty_then_flow_and_heartbeat` title check) and Task 6 (`Pages.test_pages_served_and_escape_only`).

---

## File Structure

| File | Responsibility |
|---|---|
| `modelhub/klip.py` | pure validation: URL, job params, review and clip meta, byte ranges, slug |
| `modelhub/klip_db.py` | SQLite schema, atomic claim, state transitions, cleanup |
| `modelhub/klip_routes.py` | HTTP handlers, dispatch, worker auth, file receive/stream |
| `modelhub/klip.html`, `modelhub/klip.js` | `/klip` page |
| `modelhub/server.py` | import, PAGES entries, dispatch hooks, `do_PUT`, startup, cleanup thread |
| `modelhub/studio.html` | nav link |
| `test_klip.py`, `test_klip_http.py` | unit and HTTP tests (repo root, like the other `test_*.py`) |

Source for each file: `docs/superpowers/plans/2026-12-11-klip-studio-queue.assets/` (`A` below).

## Task 0: Branch setup

**Files:** none.

- [ ] **Step 1:** Branch from the Studio code and bring the spec and this plan.

```bash
cd "/home/faqihhakim/Server Agent/agent-vps"
git switch feat/arka-brand && git switch -c feat/klip-studio
git checkout feat/modelhub -- docs/superpowers
git commit -m "docs: add klip studio spec and plan"
```

- [ ] **Step 2:** Baseline: `python3 -m unittest test_studio test_modelhub 2>&1 | tail -3` → `OK`.

## Task 1: Validators (`klip.py`)

**Files:** Create `modelhub/klip.py`, `test_klip.py` (classes `YoutubeUrl`, `ParseJob`, `ParseReview`, `ClipMeta`, `ByteRange`, `Helpers` only at this step).

**Interfaces:** Produces `valid_id`, `youtube_url`, `parse_job`, `parse_review`, `parse_clip_meta`, `parse_range(header, size) -> (start, end) | None`, raises `ValueError` if unsatisfiable, `slug`; constants `FILES`, `FILE_TYPES`, `PRESETS`, `STAGES`, `ACTIONS`, `MAX_TITLE`.

- [ ] **Step 1:** Copy `A/test_klip.py` to `test_klip.py`, then delete the `Queue` class and the `klip_db` import (they return in Task 2). Run `python3 -m unittest test_klip` → FAIL `No module named 'modelhub.klip'`.
- [ ] **Step 2:** `cp A/modelhub/klip.py modelhub/klip.py`.
- [ ] **Step 3:** `python3 -m unittest test_klip` → OK (about 15 tests).
- [ ] **Step 4:** `git add modelhub/klip.py test_klip.py && git commit -m "feat: add klip input validators"`

## Task 2: Queue (`klip_db.py`)

**Files:** Create `modelhub/klip_db.py`; restore the `Queue` class and `klip_db` import in `test_klip.py` (copy `A/test_klip.py` over it).

**Interfaces:** Consumes Task 1. Produces `Db(path)` with `create_job(params)->id`, `count_active_jobs`, `get_job`, `list_jobs`, `get_clip`, `get_task`, `review(clip_id, parsed)`, `touch_worker`, `worker_seen`, `claim_task`, `progress(task_id, stage, fraction, title=None)->bool`, `add_clip(task_id, meta)->id`, `mark_file(clip_id, name)`, `complete_task(task_id, updates)`, `fail_task(task_id, code, msg)`, `cleanup(media_root)->int`, plus `new_id()` and constants `WORKER_ONLINE_S=60`, `STALE_CLAIM_S=1800`, `MAX_ATTEMPTS=3`.

- [ ] **Step 1:** Run `python3 -m unittest test_klip.Queue` → FAIL (module missing).
- [ ] **Step 2:** `cp A/modelhub/klip_db.py modelhub/klip_db.py`.
- [ ] **Step 3:** `python3 -m unittest test_klip` → 28 tests OK.
- [ ] **Step 4:** `git add modelhub/klip_db.py test_klip.py && git commit -m "feat: add klip job queue on sqlite"`

## Task 3: Routes skeleton, dispatch and server wiring

**Files:** Create `modelhub/klip_routes.py`, `test_klip_http.py` (base class `Http` and `Pages` only for now); Modify `modelhub/server.py`, `modelhub/studio.html`.

**Interfaces:** Consumes Task 2. Produces `owns(path)`, `handle(handler, method)`, `configure(db_path=None, media_dir=None)`, `media()`, `db()`, `cleanup_once()`, `cleanup_loop()`; handler helpers it relies on from `server.Handler`: `send_json`, `read_json(limit)`, `host_ok()`.

- [ ] **Step 1:** Copy `A/test_klip_http.py` and keep only the imports, `Http`, and `Pages` (Pages asserts `/klip` and `/klip.js` are served and `innerHTML` never appears). Run → FAIL.
- [ ] **Step 2:** `cp A/modelhub/klip_routes.py modelhub/`, then `patch modelhub/server.py < A/server.py.diff` and `patch modelhub/studio.html < A/studio.html.diff`. Create placeholder-free page files in Task 6; for now `Pages` stays failing, so skip it with `-k` until Task 6.
- [ ] **Step 3:** `python3 -c "import modelhub.server"` → no error; `git diff --stat modelhub/server.py` shows only the 21 diff lines' worth.
- [ ] **Step 4:** `git add -A modelhub test_klip_http.py && git commit -m "feat: wire klip routes into modelhub server"`

## Task 4: Browser API and media streaming

**Files:** `test_klip_http.py` (add `Browser`, `Media`).

- [ ] **Step 1:** Add classes `Browser` and `Media` from `A/test_klip_http.py` (Media's setUp uses worker routes from Task 5, so add `Media` in Task 5; add only `Browser` now). Run → expect PASS for the routes already in `klip_routes.py` (`jobs_list`, `jobs_create`, `jobs_get`, `clip_review`, host guard, queue cap, 415/400/404 cases).
- [ ] **Step 2:** Mutation check, proving the tests bite: change `MAX_ACTIVE_JOBS` check to `>` instead of `>=` and confirm `test_queue_cap` fails, then revert.
- [ ] **Step 3:** Commit `test: cover klip browser api`.

## Task 5: Worker API, uploads, Range

**Files:** `test_klip_http.py` (add `Worker`, `Media`).

- [ ] **Step 1:** Add `Worker` and `Media` from `A/test_klip_http.py`. Run `python3 -m unittest test_klip_http` → all but `Pages` PASS (code is already installed from Task 3).
- [ ] **Step 2:** Mutation checks (each must fail a test, then revert): drop `os.replace` temp-file cleanup in `receive`; return 200 instead of 416 in `send_file`; remove `hmac.compare_digest`.
- [ ] **Step 3:** Commit `test: cover klip worker api, uploads and range`.

## Task 6: `/klip` page

**Files:** Create `modelhub/klip.html`, `modelhub/klip.js`.

- [ ] **Step 1:** `cp A/modelhub/klip.html A/modelhub/klip.js modelhub/`.
- [ ] **Step 2:** `node --check modelhub/klip.js && python3 -m unittest test_klip_http test_klip` → 43 tests OK.
- [ ] **Step 3:** Browser check with Playwright MCP at 390 px width: form, empty list, "Worker offline" banner. Create a job via the form; confirm it shows `antre`. A fake worker (curl with token) claims, posts a clip with `<img src=x onerror=alert(1)>` as title, uploads `preview.mp4`, completes; confirm the title shows as literal text and no dialog fires.
- [ ] **Step 4:** Commit `feat: add klip studio page`.

## Task 7: Deploy to the VPS

**Files:** VPS only. Do not assume paths: resolve them first (an earlier review found the tracked unit runs a different checkout than `~/agent-vps`).

- [ ] **Step 1:** Resolve the live service: `ssh agent-vps 'systemctl cat modelhub | grep -E "User=|WorkingDirectory=|EnvironmentFile=|ExecStart="; systemctl is-active modelhub'`. Use that working directory, user and environment file in every step below.
- [ ] **Step 2:** Compare before overwriting: in that directory, `git status --short`, current branch and `diff` of `modelhub/server.py` against `feat/arka-brand`. Back up the directory. Stop and ask if it holds uncommitted work.
- [ ] **Step 3:** Push `feat/klip-studio` with `~/.local/bin/git-push-notify`, then fetch and check it out in that directory.
- [ ] **Step 4:** Create the token without printing it, in the unit's environment file: `grep -q '^KLIP_WORKER_TOKEN=' ENVFILE || printf 'KLIP_WORKER_TOKEN=%s\n' "$(openssl rand -hex 32)" >> ENVFILE; chmod 600 ENVFILE`.
- [ ] **Step 5:** Test, then restart only if the tests passed: `set -o pipefail; python3 -m unittest test_klip test_klip_http && sudo systemctl restart modelhub`.
- [ ] **Step 6:** Verify after restart without touching the queue (never claim a real task as a smoke test): `curl -fsS -o /dev/null localhost:8095/klip`; `curl -fsS localhost:8095/api/klip/jobs` returns JSON; with the real token (read from the env file inside the shell, never echoed) an upload to a bogus clip id answers 404, with a wrong token 401. Then on the phone over the tailnet URL: create a job, check the "worker offline" banner, and later play, edit, approve, download and copy a caption of a real clip.
- [ ] **Step 7:** Roll back (restore the backup and restart) if any check fails.

## Worker API contract (for Plan 2)

All requests: `Authorization: Bearer <KLIP_WORKER_TOKEN>`; JSON bodies are objects with `Content-Type: application/json` (empty body is rejected, send `{}` for claim; `NaN`/`Infinity` are rejected).

**Lease.** `claim` returns `task.lease`. Every later write for that task must carry it (`"lease"` in JSON bodies, `X-Klip-Task` + `X-Klip-Lease` headers on uploads). A task requeued after 1800 s without progress gets a new lease; the old worker then gets 404 on everything. `progress` renews the claim, so send it at least every few minutes. A task cancelled because its clip was rejected, edited or regenerated also answers 404: stop and claim again.

| Call | Body | Result |
|---|---|---|
| `POST /api/klip/worker/claim` | `{}` | `{"task": null}` or `{"task": {id, lease, kind: process\|render\|regenerate, job_id, clip_id, attempt, payload, job, clip?}}`; every call is a heartbeat |
| `POST /api/klip/worker/tasks/<id>/progress` | `{lease, stage: fetching\|transcribing\|analyzing\|rendering, progress: 0-1, title?}` | `{ok}`; 404 if not active or wrong lease |
| `POST /api/klip/worker/tasks/<id>/clips` | `{lease, title, hook, caption, hashtags, lines[{id,text,start,end}], duration, clipspec}` (process tasks only) | `201 {id}` |
| `PUT /api/klip/worker/clips/<id>/files/<name>` | raw bytes, `Content-Length` required, headers `X-Klip-Task`, `X-Klip-Lease` | `{bytes}`; names from `klip.FILES`; 409 if the claim vanished mid-upload |
| `POST /api/klip/worker/tasks/<id>/complete` | `{lease, clips: [{id, ...meta}]}` | `{ok}` |
| `POST /api/klip/worker/tasks/<id>/fail` | `{lease, code: [a-z0-9_]{1,40}, msg}` | `{ok}` |

Completion rules: a **process** task keeps only clips whose `preview.mp4` was uploaded (none left = job `failed: no_clips`). A **render** task for an edit must upload a new `preview.mp4` and return the updated `clipspec` for its own clip; a **final** render must upload `final.mp4`; a **regenerate** task must upload a new `preview.mp4`. Missing output marks the clip `render_failed` (the owner can retry). A render or regenerate task can only update its own clip. Edit and regenerate clear the clip's published files, so the owner never sees video that does not match the text.

Browser extras: `POST /api/klip/jobs/<id>/retry` requeues a failed job.

## Self-review

- **Spec coverage:** API (sec 5) → Tasks 3-5; data and statuses (6) → Task 2; page (7) → Task 6; cleanup and security (8) → Tasks 2, 4, 5, 7; tests (9) → all tasks. Out of scope here and covered by Plan 2: fetch, transcribe, analyze, subtitles, render (spec sec 4, build order 1 and 5). The spec lists `PUT` upload under `/worker/clips/<id>/files/<name>` and progress under `/worker/jobs/<id>/`; this plan uses `/worker/tasks/<id>/` for progress and fail because progress belongs to a task, not a job (spec updated by this contract).
- **Placeholders:** none; code lives in `A/` and is already verified.
- **Type consistency:** names in Interfaces blocks match `klip.py`, `klip_db.py`, `klip_routes.py` as copied.
- **Known limits:** `/media/klip` is not behind the worker token, only the Host guard, same as the rest of Studio; `regenerate` and `edit` task kinds are produced by `Db.review` and consumed by the worker in Plan 2.
