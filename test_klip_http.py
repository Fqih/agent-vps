import http.client
import json
import os
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from modelhub import klip_routes, server

WATCH = "https://youtu.be/dQw4w9WgXcQ"
TOKEN = "t0ken-for-tests"
META = {"title": "Klip <b>satu</b>", "hook": "Hook", "caption": "Caption", "hashtags": ["#a"],
        "lines": [{"id": "l1", "text": "halo", "start": 0, "end": 1}], "duration": 30, "clipspec": {"v": 1}}


class Http(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        klip_routes.configure(Path(self.tmp.name) / "k.sqlite", Path(self.tmp.name) / "media")
        env = mock.patch.dict(os.environ, {"KLIP_WORKER_TOKEN": TOKEN})
        env.start()
        self.addCleanup(env.stop)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.httpd.cfg = {}
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def call(self, method, path, body=None, token=TOKEN, headers=None, raw=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
        head = dict(headers or {})
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            head["Content-Type"] = "application/json"
        if token:
            head["Authorization"] = "Bearer " + token
        conn.request(method, path, body=data, headers=head)
        resp = conn.getresponse()
        payload = resp.read()
        conn.close()
        return resp.status, payload, resp

    def js(self, *args, **kw):
        status, payload, _ = self.call(*args, **kw)
        return status, json.loads(payload or b"{}")

    def make_job(self):
        status, out = self.js("POST", "/api/klip/jobs", {"url": WATCH, "rights_note": "kanal sendiri"}, token=None)
        self.assertEqual(status, 201)
        return out["id"]

    def process(self, job_id):
        _, claim = self.js("POST", "/api/klip/worker/claim", {})
        task = claim["task"]
        self.assertEqual(task["kind"], "process")
        status, out = self.js("POST", "/api/klip/worker/tasks/%s/clips" % task["id"], dict(META, lease=task["lease"]))
        self.assertEqual(status, 201)
        self.task = task
        return task["id"], out["id"]

    def upload(self, clip_id, name, data, token=TOKEN, task=None):
        task = task or self.task
        return self.call("PUT", "/api/klip/worker/clips/%s/files/%s" % (clip_id, name), raw=data, token=token,
                         headers={"Content-Type": "application/octet-stream", "X-Klip-Task": task["id"],
                                  "X-Klip-Lease": task["lease"]})

    def lease(self, **body):
        return dict(body, lease=self.task["lease"])


class Browser(Http):
    def test_create_list_get_and_xss_title_stays_data(self):
        job_id = self.make_job()
        _, listing = self.js("GET", "/api/klip/jobs", token=None)
        self.assertEqual([j["id"] for j in listing["jobs"]], [job_id])
        self.assertFalse(listing["worker"]["online"])
        status, job = self.js("GET", "/api/klip/jobs/" + job_id, token=None)
        self.assertEqual((status, job["status"]), (200, "queued"))
        self.assertNotIn("rights_note\": null", json.dumps(job))

    def test_validation_and_unknown(self):
        self.assertEqual(self.js("POST", "/api/klip/jobs", {"url": "https://evil.com/x", "rights_note": "x1x"})[0], 400)
        self.assertEqual(self.js("POST", "/api/klip/jobs", {"url": WATCH})[0], 400)
        self.assertEqual(self.js("POST", "/api/klip/jobs", raw=b"{}", headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.js("POST", "/api/klip/jobs", raw=b"{nope", headers={"Content-Type": "application/json"})[0], 400)
        self.assertEqual(self.js("GET", "/api/klip/jobs/zzzzzzzz")[0], 404)
        self.assertEqual(self.js("GET", "/api/klip/nothing")[0], 404)
        self.assertEqual(self.js("GET", "/api/klip/jobs/../../etc")[0], 404)

    def test_queue_cap(self):
        with mock.patch.object(klip_routes, "MAX_ACTIVE_JOBS", 1):
            self.make_job()
            status, _ = self.js("POST", "/api/klip/jobs", {"url": WATCH, "rights_note": "kanal sendiri"})
            self.assertEqual(status, 429)

    def test_host_guard(self):
        with mock.patch.object(server, "HOSTS", {"studio.example"}):
            status, _ = self.js("GET", "/api/klip/jobs", headers={"Host": "evil.example"})
            self.assertEqual(status, 403)
            status, _ = self.js("GET", "/api/klip/jobs", headers={"Host": "studio.example"})
            self.assertEqual(status, 200)

    def test_review_unknown_and_bad_action(self):
        self.assertEqual(self.js("POST", "/api/klip/clips/nope123456/review", {"action": "approve"})[0], 404)
        self.assertEqual(self.js("POST", "/api/klip/clips/nope123456/review", {"action": "burn"})[0], 400)


class Hardening(Http):
    def test_non_object_bodies_get_400(self):
        job_id = self.make_job()
        _, claim = self.js("POST", "/api/klip/worker/claim", {})
        tid = claim["task"]["id"]
        for path in ("progress", "clips", "complete", "fail"):
            for raw in (b"null", b"[1]", b'"x"', b"5"):
                status, _ = self.js("POST", "/api/klip/worker/tasks/%s/%s" % (tid, path), raw=raw,
                                    headers={"Content-Type": "application/json"})
                self.assertEqual(status, 400, (path, raw))
        self.assertEqual(self.js("POST", "/api/klip/jobs", raw=b"null", headers={"Content-Type": "application/json"},
                                 token=None)[0], 400)

    def test_non_finite_numbers_rejected(self):
        self.make_job()
        _, claim = self.js("POST", "/api/klip/worker/claim", {})
        task = claim["task"]
        raw = b'{"lease": "%s", "duration": NaN}' % task["lease"].encode()
        status, _ = self.js("POST", "/api/klip/worker/tasks/%s/clips" % task["id"], raw=raw,
                            headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400)

    def test_bad_content_length_gets_a_reply(self):
        job_id = self.make_job()
        _, clip_id = self.process(job_id)
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
        conn.putrequest("PUT", "/api/klip/worker/clips/%s/files/thumb.jpg" % clip_id)
        for key, value in (("Authorization", "Bearer " + TOKEN), ("X-Klip-Task", self.task["id"]),
                           ("X-Klip-Lease", self.task["lease"]), ("Content-Length", "abc")):
            conn.putheader(key, value)
        conn.endheaders()
        self.assertEqual(conn.getresponse().status, 400)

    def test_upload_without_lease_is_refused(self):
        job_id = self.make_job()
        _, clip_id = self.process(job_id)
        status, _, _ = self.call("PUT", "/api/klip/worker/clips/%s/files/preview.mp4" % clip_id, raw=b"x")
        self.assertEqual(status, 404)

    def test_progress_must_be_a_real_fraction(self):
        self.make_job()
        _, claim = self.js("POST", "/api/klip/worker/claim", {})
        task = claim["task"]
        for raw in (b'{"lease": "%s", "stage": "rendering", "progress": 1e400}', b'{"lease": "%s", "stage": "rendering", "progress": 7}',
                    b'{"lease": "%s", "stage": "rendering", "progress": -1}'):
            status, _ = self.js("POST", "/api/klip/worker/tasks/%s/progress" % task["id"],
                                raw=raw % task["lease"].encode(), headers={"Content-Type": "application/json"})
            self.assertEqual(status, 400, raw)

    def test_stale_upload_cannot_clobber_a_newer_file(self):
        job_id = self.make_job()
        _, clip_id = self.process(job_id)
        self.upload(clip_id, "preview.mp4", b"NEW-PREVIEW")
        old = dict(self.task, lease="lease-lama")
        self.assertEqual(self.upload(clip_id, "preview.mp4", b"OLD", task=old)[0], 404)
        path = klip_routes.media() / klip_routes.db().get_clip(clip_id)["job_id"] / clip_id / "preview.mp4"
        self.assertEqual(path.read_bytes(), b"NEW-PREVIEW")

    def test_stalled_clients_time_out(self):
        self.assertEqual(server.Handler.timeout, 60)

    def test_media_needs_the_file_to_be_listed_and_is_nosniff(self):
        job_id = self.make_job()
        _, clip_id = self.process(job_id)
        self.upload(clip_id, "preview.mp4", b"0123456789")
        path = "/media/klip/%s/" % clip_id
        status, _, resp = self.call("GET", path + "preview.mp4", token=None)
        self.assertEqual((status, resp.getheader("X-Content-Type-Options")), (200, "nosniff"))
        (klip_routes.media() / klip_routes.db().get_clip(clip_id)["job_id"] / clip_id / "final.mp4").write_bytes(b"old")
        self.assertEqual(self.call("GET", path + "final.mp4", token=None)[0], 404)  # on disk but not published

    def test_retry_failed_job_over_http(self):
        job_id = self.make_job()
        _, claim = self.js("POST", "/api/klip/worker/claim", {})
        self.js("POST", "/api/klip/worker/tasks/%s/fail" % claim["task"]["id"],
                {"code": "fetch_error", "msg": "x", "lease": claim["task"]["lease"]})
        self.assertEqual(self.js("POST", "/api/klip/jobs/%s/retry" % job_id, {}, token=None)[0], 200)
        self.assertEqual(self.js("POST", "/api/klip/jobs/%s/retry" % job_id, {}, token=None)[0], 409)
        self.assertEqual(self.js("POST", "/api/klip/jobs/nope123456/retry", {}, token=None)[0], 404)
        self.assertEqual(self.js("GET", "/api/klip/jobs/" + job_id, token=None)[1]["status"], "queued")

    def test_unknown_line_id_named_like_a_status_is_400_not_409(self):
        job_id = self.make_job()
        _, clip_id = self.process(job_id)
        self.upload(clip_id, "preview.mp4", b"x")
        self.js("POST", "/api/klip/worker/tasks/%s/complete" % self.task["id"], self.lease(clips=[]))
        status, _ = self.js("POST", "/api/klip/clips/%s/review" % clip_id,
                            {"action": "edit", "lines": [{"id": "berstatus", "text": "x"}]}, token=None)
        self.assertEqual(status, 400)

    def test_pages_obey_the_host_guard(self):
        with mock.patch.object(server, "HOSTS", {"studio.example"}):
            self.assertEqual(self.call("GET", "/klip", token=None, headers={"Host": "evil.example"})[0], 403)
            self.assertEqual(self.call("GET", "/klip.js", token=None, headers={"Host": "evil.example"})[0], 403)
            self.assertEqual(self.call("GET", "/klip", token=None, headers={"Host": "studio.example"})[0], 200)


class Pages(Http):
    def test_pages_served_and_escape_only(self):
        status, body, _ = self.call("GET", "/klip", token=None)
        self.assertEqual(status, 200)
        self.assertIn(b"klip.js", body)
        status, js, _ = self.call("GET", "/klip.js", token=None)
        self.assertEqual(status, 200)
        self.assertNotIn(b"innerHTML", js)


class Worker(Http):
    def test_token_required(self):
        self.assertEqual(self.js("POST", "/api/klip/worker/claim", {}, token=None)[0], 401)
        self.assertEqual(self.js("POST", "/api/klip/worker/claim", {}, token="wrong")[0], 401)
        self.assertEqual(self.js("POST", "/api/klip/worker/claim", {}, token="é" * 3)[0], 401)
        with mock.patch.dict(os.environ, {"KLIP_WORKER_TOKEN": ""}):
            self.assertEqual(self.js("POST", "/api/klip/worker/claim", {})[0], 503)
        self.assertEqual(self.upload("abcdefgh", "final.mp4", b"x", token="wrong", task={"id": "t", "lease": "l"})[0], 401)

    def test_claim_empty_then_flow_and_heartbeat(self):
        self.assertIsNone(self.js("POST", "/api/klip/worker/claim", {})[1]["task"])
        _, listing = self.js("GET", "/api/klip/jobs", token=None)
        self.assertTrue(listing["worker"]["online"])
        job_id = self.make_job()
        task_id, clip_id = self.process(job_id)
        self.assertEqual(self.js("POST", "/api/klip/worker/tasks/%s/progress" % task_id,
                                 self.lease(stage="rendering", progress=0.5))[0], 200)
        self.assertEqual(self.js("POST", "/api/klip/worker/tasks/%s/progress" % task_id,
                                 self.lease(stage="bogus", progress=0.5))[0], 400)
        self.assertEqual(self.js("POST", "/api/klip/worker/tasks/%s/progress" % task_id,
                                 self.lease(stage="rendering", progress=True))[0], 400)
        self.assertEqual(self.upload(clip_id, "preview.mp4", b"0123456789")[0], 200)
        self.assertEqual(self.js("POST", "/api/klip/worker/tasks/%s/complete" % task_id, self.lease(clips=[]))[0], 200)
        job = self.js("GET", "/api/klip/jobs/" + job_id)[1]
        self.assertEqual(job["status"], "ready_for_review")
        self.assertEqual(job["clips"][0]["files"]["preview.mp4"].split("?")[0], "/media/klip/%s/preview.mp4" % clip_id)
        self.assertEqual(job["clips"][0]["title"], "Klip <b>satu</b>")  # raw data; the page must escape it

    def test_fail_task(self):
        job_id = self.make_job()
        _, claim = self.js("POST", "/api/klip/worker/claim", {})
        tid, lease = claim["task"]["id"], claim["task"]["lease"]
        self.assertEqual(self.js("POST", "/api/klip/worker/tasks/%s/fail" % tid,
                                 {"code": "Bad Code", "msg": "x", "lease": lease})[0], 400)
        self.assertEqual(self.js("POST", "/api/klip/worker/tasks/%s/fail" % tid,
                                 {"code": "private_video", "msg": "x", "lease": "salah"})[0], 404)
        self.assertEqual(self.js("POST", "/api/klip/worker/tasks/%s/fail" % tid,
                                 {"code": "private_video", "msg": "x", "lease": lease})[0], 200)
        job = self.js("GET", "/api/klip/jobs/" + job_id)[1]
        self.assertEqual((job["status"], job["error_code"]), ("failed", "private_video"))

    def test_parallel_claims_hand_out_one_task(self):
        self.make_job()
        got = []

        def claim():
            got.append(self.js("POST", "/api/klip/worker/claim", {})[1]["task"])
        threads = [threading.Thread(target=claim) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len([t for t in got if t]), 1)

    def test_upload_rules(self):
        job_id = self.make_job()
        _, clip_id = self.process(job_id)
        self.assertEqual(self.upload(clip_id, "../../x.mp4", b"x")[0], 404)
        self.assertEqual(self.upload(clip_id, "final.mp4", b"x", task=dict(self.task, lease="salah"))[0], 404)
        self.assertEqual(self.upload(clip_id, "evil.exe", b"x")[0], 404)
        self.assertEqual(self.upload("nope123456", "final.mp4", b"x")[0], 404)
        self.assertEqual(self.upload(clip_id, "final.mp4", b"")[0], 413)
        with mock.patch.object(klip_routes, "MAX_UPLOAD", 4):
            self.assertEqual(self.upload(clip_id, "final.mp4", b"12345")[0], 413)
        with mock.patch.object(klip_routes, "MIN_UPLOAD_DISK_BYTES", 1 << 60):
            self.assertEqual(self.upload(clip_id, "final.mp4", b"x")[0], 507)
        self.assertEqual(list((klip_routes.media()).rglob("*.mp4")), [])

    def test_interrupted_upload_leaves_nothing(self):
        job_id = self.make_job()
        _, clip_id = self.process(job_id)
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_port, timeout=5)
        conn.putrequest("PUT", "/api/klip/worker/clips/%s/files/final.mp4" % clip_id)
        conn.putheader("Authorization", "Bearer " + TOKEN)
        conn.putheader("X-Klip-Task", self.task["id"])
        conn.putheader("X-Klip-Lease", self.task["lease"])
        conn.putheader("Content-Length", "1000")
        conn.endheaders()
        conn.send(b"only-part")
        conn.close()
        for _ in range(100):  # wait until the handler saw the .part file and cleaned it up
            threading.Event().wait(0.05)
            if getattr(klip_routes, "_cleaned_uploads", 0) >= 1:
                break
        self.assertGreaterEqual(klip_routes._cleaned_uploads, 1)
        self.assertEqual(list(klip_routes.media().rglob("*.part")), [])
        self.assertEqual(list(klip_routes.media().rglob("final.mp4")), [])
        clips = self.js("GET", "/api/klip/jobs/" + job_id)[1]["clips"]
        self.assertEqual(len(clips), 1)
        self.assertNotIn("final.mp4", clips[0]["files"])


class Media(Http):
    def setUp(self):
        super().setUp()
        self.job_id = self.make_job()
        _, self.clip_id = self.process(self.job_id)
        self.upload(self.clip_id, "final.mp4", b"0123456789")
        self.path = "/media/klip/%s/final.mp4" % self.clip_id

    def test_full_and_ranges(self):
        status, body, resp = self.call("GET", self.path, token=None)
        self.assertEqual((status, body, resp.getheader("Accept-Ranges")), (200, b"0123456789", "bytes"))
        for header, expect, want in (("bytes=2-4", b"234", "bytes 2-4/10"), ("bytes=7-", b"789", "bytes 7-9/10"),
                                     ("bytes=-3", b"789", "bytes 7-9/10"), ("bytes=5-999", b"56789", "bytes 5-9/10")):
            status, body, resp = self.call("GET", self.path, token=None, headers={"Range": header})
            self.assertEqual((status, body, resp.getheader("Content-Range")), (206, expect, want), header)

    def test_unsatisfiable_range(self):
        status, _, resp = self.call("GET", self.path, token=None, headers={"Range": "bytes=50-60"})
        self.assertEqual((status, resp.getheader("Content-Range")), (416, "bytes */10"))

    def test_download_and_traversal(self):
        _, _, resp = self.call("GET", self.path + "?download=1", token=None)
        self.assertIn("attachment", resp.getheader("Content-Disposition"))
        self.assertNotIn("<", resp.getheader("Content-Disposition"))
        for bad in ("/media/klip/%s/../../x.mp4" % self.clip_id, "/media/klip/%s/preview.mp4" % self.clip_id,
                    "/media/klip/nope123456/final.mp4", "/media/klip/%s/passwd" % self.clip_id):
            self.assertEqual(self.call("GET", bad, token=None)[0], 404, bad)


if __name__ == "__main__":
    unittest.main()
