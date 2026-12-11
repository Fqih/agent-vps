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
        status, out = self.js("POST", "/api/klip/worker/tasks/%s/clips" % task["id"], META)
        self.assertEqual(status, 201)
        return task["id"], out["id"]

    def upload(self, clip_id, name, data, token=TOKEN):
        return self.call("PUT", "/api/klip/worker/clips/%s/files/%s" % (clip_id, name), raw=data, token=token,
                         headers={"Content-Type": "application/octet-stream"})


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
        self.assertEqual(self.upload("abcdefgh", "final.mp4", b"x", token="wrong")[0], 401)

    def test_claim_empty_then_flow_and_heartbeat(self):
        self.assertIsNone(self.js("POST", "/api/klip/worker/claim", {})[1]["task"])
        _, listing = self.js("GET", "/api/klip/jobs", token=None)
        self.assertTrue(listing["worker"]["online"])
        job_id = self.make_job()
        task_id, clip_id = self.process(job_id)
        self.assertEqual(self.js("POST", "/api/klip/worker/tasks/%s/progress" % task_id,
                                 {"stage": "rendering", "progress": 0.5})[0], 200)
        self.assertEqual(self.js("POST", "/api/klip/worker/tasks/%s/progress" % task_id,
                                 {"stage": "bogus", "progress": 0.5})[0], 400)
        self.assertEqual(self.js("POST", "/api/klip/worker/tasks/%s/progress" % task_id,
                                 {"stage": "rendering", "progress": True})[0], 400)
        self.assertEqual(self.upload(clip_id, "preview.mp4", b"0123456789")[0], 200)
        self.assertEqual(self.js("POST", "/api/klip/worker/tasks/%s/complete" % task_id, {"clips": []})[0], 200)
        job = self.js("GET", "/api/klip/jobs/" + job_id)[1]
        self.assertEqual(job["status"], "ready_for_review")
        self.assertEqual(job["clips"][0]["files"]["preview.mp4"].split("?")[0], "/media/klip/%s/preview.mp4" % clip_id)
        self.assertEqual(job["clips"][0]["title"], "Klip <b>satu</b>")  # raw data; the page must escape it

    def test_fail_task(self):
        job_id = self.make_job()
        _, claim = self.js("POST", "/api/klip/worker/claim", {})
        tid = claim["task"]["id"]
        self.assertEqual(self.js("POST", "/api/klip/worker/tasks/%s/fail" % tid, {"code": "Bad Code", "msg": "x"})[0], 400)
        self.assertEqual(self.js("POST", "/api/klip/worker/tasks/%s/fail" % tid, {"code": "private_video", "msg": "x"})[0], 200)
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
        conn.putheader("Content-Length", "1000")
        conn.endheaders()
        conn.send(b"only-part")
        conn.close()
        for _ in range(50):
            threading.Event().wait(0.05)
            if not list(klip_routes.media().rglob("*.part")):
                break
        self.assertEqual(list(klip_routes.media().rglob("*.part")), [])
        self.assertEqual(list(klip_routes.media().rglob("final.mp4")), [])
        self.assertNotIn("final.mp4", (self.js("GET", "/api/klip/jobs/" + job_id)[1]["clips"] or [{"files": {}}])[0]["files"])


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
