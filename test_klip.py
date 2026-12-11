import tempfile
import threading
import unittest
from pathlib import Path

from modelhub import klip, klip_db

VIDEO = "dQw4w9WgXcQ"
WATCH = "https://www.youtube.com/watch?v=" + VIDEO


class YoutubeUrl(unittest.TestCase):
    def test_canonicalises_watch_short_and_shorts(self):
        for url in ("https://youtu.be/%s?t=42" % VIDEO, WATCH + "&list=PL1&t=9", "https://m.youtube.com/watch?v=" + VIDEO,
                    "https://www.youtube.com/shorts/" + VIDEO, "https://www.youtube.com/live/" + VIDEO,
                    "  https://youtube.com/watch?v=%s  " % VIDEO):
            self.assertEqual(klip.youtube_url(url), WATCH, url)

    def test_rejects_other_hosts_schemes_and_tricks(self):
        for url in ("http://youtu.be/" + VIDEO, "https://evil.com/watch?v=" + VIDEO,
                    "https://youtube.com.evil.com/watch?v=" + VIDEO, "https://youtube.com@evil.com/watch?v=" + VIDEO,
                    "https://user:pw@youtube.com/watch?v=" + VIDEO, "https://youtube.com:8443/watch?v=" + VIDEO,
                    "https://www.youtube.com/watch", "https://www.youtube.com/watch?v=short",
                    "https://www.youtube.com/playlist?list=PL1", "file:///etc/passwd", "", None, 5,
                    "https://youtu.be/" + "a" * 400, "https://youtu.be/%s/extra" % VIDEO):
            with self.assertRaises(ValueError, msg=url):
                klip.youtube_url(url)


class ParseJob(unittest.TestCase):
    OK = {"url": "https://youtu.be/" + VIDEO, "rights_note": "podcast sendiri"}

    def test_defaults(self):
        self.assertEqual(klip.parse_job(self.OK), {
            "url": WATCH, "count": 8, "min_s": 30, "max_s": 60, "preset": "karaoke_bold",
            "rights_note": "podcast sendiri"})

    def test_rejects_bad_input(self):
        for patch in ({"rights_note": ""}, {"rights_note": "  "}, {"rights_note": "x" * 501}, {"count": 0},
                      {"count": 21}, {"count": True}, {"count": "8"}, {"min_s": 9}, {"min_s": 90, "max_s": 60},
                      {"max_s": 181}, {"preset": "rainbow"}, {"url": "https://evil.com/x"}):
            with self.assertRaises(ValueError, msg=patch):
                klip.parse_job(dict(self.OK, **patch))
        with self.assertRaises(ValueError):
            klip.parse_job([])


class ParseReview(unittest.TestCase):
    def test_plain_actions(self):
        for action in ("approve", "reject", "regenerate"):
            self.assertEqual(klip.parse_review({"action": action}), {"action": action})

    def test_edit_fields_are_trimmed(self):
        body = {"action": "edit", "hook": " Judul ", "caption": "c", "hashtags": ["#a", "#b_2"],
                "lines": [{"id": "l1", "text": " halo "}]}
        self.assertEqual(klip.parse_review(body), {"action": "edit", "edit": {
            "hook": "Judul", "caption": "c", "hashtags": ["#a", "#b_2"], "lines": [{"id": "l1", "text": "halo"}]}})

    def test_rejects_bad_input(self):
        for body in ({"action": "delete"}, {}, [], {"action": "edit"}, {"action": "edit", "hook": ""},
                     {"action": "edit", "hook": "x" * 121}, {"action": "edit", "hashtags": ["a"]},
                     {"action": "edit", "hashtags": "#a"}, {"action": "edit", "lines": []},
                     {"action": "edit", "lines": [{"id": "../x", "text": "a"}]},
                     {"action": "edit", "lines": [{"id": "l1", "text": ""}]}):
            with self.assertRaises(ValueError, msg=body):
                klip.parse_review(body)


class ClipMeta(unittest.TestCase):
    def test_accepts_worker_fields_and_ignores_the_rest(self):
        meta = klip.parse_clip_meta({
            "id": "ignored", "title": "Klip 1", "hook": "Dengar ini", "caption": "cap", "hashtags": ["#a"],
            "lines": [{"id": "l1", "text": "halo", "start": 0, "end": 1.5}], "duration": 42, "clipspec": {"v": 1}})
        self.assertEqual(meta["duration"], 42.0)
        self.assertEqual(meta["lines"], [{"id": "l1", "text": "halo", "start": 0.0, "end": 1.5}])
        self.assertNotIn("id", meta)

    def test_rejects_bad_fields(self):
        for body in ([], {"title": ""}, {"duration": 0}, {"duration": 601}, {"duration": True},
                     {"lines": [{"id": "l1", "text": "a"}]}, {"lines": [{"id": "l1", "text": "a", "start": -1, "end": 1}]},
                     {"clipspec": []}, {"clipspec": {"x": "y" * 200_001}}, {"hashtags": ["nohash"]}):
            with self.assertRaises(ValueError, msg=body):
                klip.parse_clip_meta(body)


class ByteRange(unittest.TestCase):
    def test_single_ranges(self):
        cases = {"bytes=0-99": (0, 99), "bytes=100-": (100, 999), "bytes=-50": (950, 999),
                 "bytes=990-5000": (990, 999), "bytes=0-0": (0, 0), "bytes=-5000": (0, 999)}
        for header, want in cases.items():
            self.assertEqual(klip.parse_range(header, 1000), want, header)

    def test_serves_whole_file_when_not_a_single_range(self):
        for header in (None, "", "bytes=0-1,5-6", "items=0-5", "bytes=-", "garbage"):
            self.assertIsNone(klip.parse_range(header, 1000), header)
        self.assertIsNone(klip.parse_range("bytes=0-9", 0))

    def test_unsatisfiable(self):
        for header in ("bytes=1000-", "bytes=2000-3000", "bytes=-0"):
            with self.assertRaises(ValueError, msg=header):
                klip.parse_range(header, 1000)


class StrictValues(unittest.TestCase):
    def test_non_finite_and_bad_intervals_rejected(self):
        for bad in (float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                klip.parse_clip_meta({"lines": [{"id": "a", "text": "x", "start": bad, "end": 1}]})
            with self.assertRaises(ValueError):
                klip.parse_clip_meta({"duration": bad})
        with self.assertRaises(ValueError):  # end before start
            klip.parse_clip_meta({"lines": [{"id": "a", "text": "x", "start": 2, "end": 1}]})
        with self.assertRaises(ValueError):  # duplicate id
            klip.parse_clip_meta({"lines": [{"id": "a", "text": "x", "start": 0, "end": 1},
                                            {"id": "a", "text": "y", "start": 1, "end": 2}]})
        with self.assertRaises(ValueError):
            klip.parse_review({"action": "edit", "lines": [{"id": "a", "text": "x"}, {"id": "a", "text": "y"}]})

    def test_inverted_range_is_ignored(self):
        self.assertIsNone(klip.parse_range("bytes=5-2", 10))


class Limits(unittest.TestCase):
    def test_clipspec_must_be_finite_and_lines_bounded(self):
        with self.assertRaises(ValueError):
            klip.parse_clip_meta({"clipspec": {"x": float("inf")}})
        with self.assertRaises(ValueError):
            klip.parse_clip_meta({"lines": [{"id": "a%d" % i, "text": "x", "start": 0, "end": 1}
                                            for i in range(klip.MAX_LINES + 1)]})
        with self.assertRaises(ValueError):
            klip.parse_clip_meta({"lines": [{"id": "a", "text": "x" * (klip.MAX_LINE + 1), "start": 0, "end": 1}]})

    def test_review_may_carry_the_seen_version(self):
        self.assertEqual(klip.parse_review({"action": "approve", "version": 3})["version"], 3)
        with self.assertRaises(ValueError):
            klip.parse_review({"action": "approve", "version": "3"})


class Helpers(unittest.TestCase):
    def test_valid_id_and_slug(self):
        self.assertTrue(klip.valid_id("abc_DEF-123"))
        for bad in ("short", "../etc/passwd", "a" * 41, "abc def1", None, 12345678, "abcdef\n"):
            self.assertFalse(klip.valid_id(bad), bad)
        self.assertEqual(klip.slug("Kenapa Orang Nyerah?! 90%"), "kenapa-orang-nyerah-90")
        self.assertEqual(klip.slug("???"), "klip")


class Queue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = klip_db.Db(Path(self.tmp.name) / "klip.sqlite")
        self.params = klip.parse_job({"url": "https://youtu.be/" + VIDEO, "rights_note": "milik sendiri"})

    def ready_clip(self, now=1000.0):
        job = self.db.create_job(self.params, now=now)
        task = self.db.claim_task(now=now)
        clip = self.db.add_clip(task["id"], task["lease"], {"title": "K", "hook": "h", "caption": "c", "hashtags": ["#a"],
                                             "lines": [{"id": "l1", "text": "halo", "start": 0.0, "end": 1.0}]}, now=now)
        self.db.mark_file(clip, "preview.mp4")
        self.db.complete_task(task["id"], task["lease"], {}, now=now)
        return job, clip

    def test_job_enters_the_queue_and_is_claimed_once(self):
        job = self.db.create_job(self.params, now=100)
        task = self.db.claim_task(now=101)
        self.assertEqual((task["kind"], task["job_id"], task["job"]["url"]), ("process", job, self.params["url"]))
        self.assertIsNone(self.db.claim_task(now=102))

    def test_parallel_claims_give_the_task_to_exactly_one_worker(self):
        self.db.create_job(self.params)
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.db.claim_task())) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(r is not None for r in results), 1)

    def test_abandoned_claim_is_requeued_then_fails_after_max_attempts(self):
        job = self.db.create_job(self.params, now=0)
        for attempt in range(klip_db.MAX_ATTEMPTS):
            task = self.db.claim_task(now=attempt * 10_000)
            self.assertEqual(task["attempt"], attempt + 1)
        self.assertIsNone(self.db.claim_task(now=klip_db.MAX_ATTEMPTS * 10_000))
        got = self.db.get_job(job)
        self.assertEqual((got["status"], got["error_code"]), ("failed", "worker_timeout"))

    def test_progress_and_complete_make_clips_reviewable(self):
        job = self.db.create_job(self.params, now=1)
        task = self.db.claim_task(now=2)
        self.assertTrue(self.db.progress(task["id"], task["lease"], "transcribing", 0.4, title="Podcast A"))
        self.assertEqual(self.db.get_job(job)["status"], "transcribing")
        clip = self.db.add_clip(task["id"], task["lease"], {"title": "Klip 1", "hook": "Dengar ini"})
        self.db.mark_file(clip, "preview.mp4")
        self.db.mark_file(clip, "preview.mp4")  # idempotent
        self.db.complete_task(task["id"], task["lease"], {clip: {"caption": "cap"}})
        got = self.db.get_job(job)
        self.assertEqual((got["status"], got["title"]), ("ready_for_review", "Podcast A"))
        self.assertEqual((got["clips"][0]["status"], got["clips"][0]["caption"], got["clips"][0]["files"]),
                         ("ready_for_review", "cap", ["preview.mp4"]))
        self.assertFalse(self.db.progress(task["id"], task["lease"], "rendering", 0.5))  # task is done now

    def test_clips_without_a_preview_do_not_count(self):
        job = self.db.create_job(self.params)
        task = self.db.claim_task()
        self.db.add_clip(task["id"], task["lease"], {"title": "tanpa preview"})
        self.db.complete_task(task["id"], task["lease"], {})
        got = self.db.get_job(job)
        self.assertEqual((got["status"], got["error_code"], got["clips"]), ("failed", "no_clips", []))

    def test_failed_tasks_mark_the_job_or_the_clip(self):
        job = self.db.create_job(self.params)
        task = self.db.claim_task()
        self.db.fail_task(task["id"], task["lease"], "fetch_error", "video privat")
        got = self.db.get_job(job)
        self.assertEqual((got["status"], got["error_code"], got["error_msg"]), ("failed", "fetch_error", "video privat"))
        _, clip = self.ready_clip()
        self.db.review(clip, {"action": "regenerate"})
        failing = self.db.claim_task()
        self.db.fail_task(failing["id"], failing["lease"], "llm_error", "model down")
        row = self.db.get_clip(clip)
        self.assertEqual((row["status"], row["error_msg"]), ("render_failed", "model down"))
        with self.assertRaises(klip_db.Conflict):  # regenerate cleared the preview, nothing to approve yet
            self.db.review(clip, {"action": "approve"})
        self.db.review(clip, {"action": "regenerate"})  # a failed clip can be retried

    def test_edit_updates_fields_bumps_version_and_queues_a_render(self):
        _, clip = self.ready_clip()
        self.db.review(clip, {"action": "edit", "edit": {"hook": "baru", "lines": [{"id": "l1", "text": "hai"}]}})
        row = self.db.get_clip(clip)
        self.assertEqual((row["status"], row["version"], row["hook"]), ("editing", 2, "baru"))
        self.assertEqual(row["lines"], [{"id": "l1", "text": "hai", "start": 0.0, "end": 1.0}])
        task = self.db.claim_task()
        self.assertEqual((task["kind"], task["clip_id"], task["payload"]["final"], task["payload"]["version"]),
                         ("render", clip, False, 2))
        self.assertEqual(task["clip"]["hook"], "baru")
        self.db.mark_file(clip, "preview.mp4")
        self.db.complete_task(task["id"], task["lease"], {clip: {"clipspec": {"v": 2}}})
        self.assertEqual(self.db.get_clip(clip)["status"], "ready_for_review")

    def test_approve_queues_a_final_render(self):
        _, clip = self.ready_clip()
        self.db.review(clip, {"action": "approve"})
        task = self.db.claim_task()
        self.assertEqual((task["kind"], task["payload"]["final"]), ("render", True))
        self.db.mark_file(clip, "final.mp4")
        self.db.complete_task(task["id"], task["lease"], {})
        got = self.db.get_clip(clip)
        self.assertEqual(got["status"], "approved")
        self.assertIn("final.mp4", got["files"])

    def test_editing_an_approved_clip_drops_its_final(self):
        _, clip = self.ready_clip()
        self.db.review(clip, {"action": "approve"})
        task = self.db.claim_task()
        self.db.mark_file(clip, "final.mp4")
        self.db.complete_task(task["id"], task["lease"], {})
        self.db.review(clip, {"action": "edit", "edit": {"caption": "x"}})
        got = self.db.get_clip(clip)
        self.assertEqual((got["status"], got["files"]), ("editing", []))

    def test_regenerate_queues_a_task_and_takes_the_new_copy(self):
        _, clip = self.ready_clip()
        self.db.review(clip, {"action": "regenerate"})
        task = self.db.claim_task()
        self.assertEqual(task["kind"], "regenerate")
        self.db.mark_file(clip, "preview.mp4")
        self.db.complete_task(task["id"], task["lease"], {clip: {"hook": "hook baru", "caption": "caption baru"}})
        got = self.db.get_clip(clip)
        self.assertEqual((got["status"], got["hook"], got["caption"]), ("ready_for_review", "hook baru", "caption baru"))

    def test_review_guards(self):
        _, clip = self.ready_clip()
        with self.assertRaises(ValueError):  # unknown subtitle line
            self.db.review(clip, {"action": "edit", "edit": {"lines": [{"id": "zz", "text": "a"}]}})
        self.assertEqual(self.db.get_clip(clip)["status"], "ready_for_review")  # nothing half-applied
        self.db.review(clip, {"action": "reject"})
        for action in ("approve", "reject", "regenerate", "edit"):
            body = {"action": action, "edit": {"hook": "x"}} if action == "edit" else {"action": action}
            with self.assertRaises(ValueError, msg=action):
                self.db.review(clip, body)
        with self.assertRaises(KeyError):
            self.db.review("nope12345", {"action": "approve"})

    def test_rejecting_while_a_render_runs_keeps_the_clip_rejected(self):
        _, clip = self.ready_clip()
        self.db.review(clip, {"action": "edit", "edit": {"hook": "baru"}})
        task = self.db.claim_task()
        self.db.review(clip, {"action": "reject"})
        with self.assertRaises(KeyError):  # the render was cancelled with the rejection
            self.db.complete_task(task["id"], task["lease"], {})
        self.assertEqual(self.db.get_clip(clip)["status"], "rejected")

    def test_worker_heartbeat(self):
        self.assertIsNone(self.db.worker_seen())
        self.db.touch_worker(now=50)
        self.assertEqual(self.db.worker_seen(), 50.0)

    def test_cleanup_drops_old_rejected_clips_and_expired_jobs_with_their_files(self):
        media = Path(self.tmp.name) / "media"
        day = 86400
        job_a, clip_a = self.ready_clip(now=0)
        job_b, clip_b = self.ready_clip(now=20 * day)
        job_c, clip_c = self.ready_clip(now=20 * day)
        self.db.review(clip_c, {"action": "reject"}, now=20 * day)
        for job, clip in ((job_a, clip_a), (job_b, clip_b), (job_c, clip_c)):
            folder = media / job / clip
            folder.mkdir(parents=True)
            (folder / "preview.mp4").write_bytes(b"x")
        removed = self.db.cleanup(media, now=20 * day + klip_db.REJECTED_HOURS * 3600 + 1)
        self.assertEqual(removed, 2)
        self.assertIsNone(self.db.get_job(job_a))
        self.assertFalse((media / job_a).exists())
        self.assertEqual([c["id"] for c in self.db.get_job(job_b)["clips"]], [clip_b])
        self.assertTrue((media / job_b / clip_b / "preview.mp4").exists())
        self.assertIsNone(self.db.get_clip(clip_c))
        self.assertFalse((media / job_c / clip_c).exists())

    def claimed_process(self, now=1000.0):
        job = self.db.create_job(self.params, now=now)
        return job, self.db.claim_task(now=now)

    def test_old_worker_is_fenced_out_after_a_requeue(self):
        job, first = self.claimed_process(now=0)
        stale = self.db.add_clip(first["id"], first["lease"], {"title": "lama"}, now=1)
        second = self.db.claim_task(now=klip_db.STALE_CLAIM_S + 5)
        self.assertEqual((second["id"], second["attempt"]), (first["id"], 2))
        self.assertNotEqual(second["lease"], first["lease"])
        self.assertIsNone(self.db.get_clip(stale))  # clips of the abandoned attempt are dropped
        with self.assertRaises(KeyError):
            self.db.add_clip(first["id"], first["lease"], {"title": "dobel"})
        with self.assertRaises(KeyError):
            self.db.complete_task(first["id"], first["lease"], {})
        with self.assertRaises(KeyError):
            self.db.fail_task(first["id"], first["lease"], "x", "y")
        self.assertFalse(self.db.progress(first["id"], first["lease"], "rendering", 0.1))
        self.assertTrue(self.db.progress(second["id"], second["lease"], "rendering", 0.1))

    def test_progress_renews_the_claim(self):
        _, task = self.claimed_process(now=0)
        self.assertTrue(self.db.progress(task["id"], task["lease"], "transcribing", 0.2, now=klip_db.STALE_CLAIM_S - 10))
        self.assertIsNone(self.db.claim_task(now=klip_db.STALE_CLAIM_S + 100))  # renewed, so still claimed
        self.assertTrue(self.db.progress(task["id"], task["lease"], "rendering", 0.5, now=klip_db.STALE_CLAIM_S + 100))

    def test_failed_process_drops_its_partial_clips(self):
        job, task = self.claimed_process()
        self.db.add_clip(task["id"], task["lease"], {"title": "setengah"})
        self.db.fail_task(task["id"], task["lease"], "render_error", "ffmpeg mati")
        self.assertEqual(self.db.get_job(job)["clips"], [])

    def test_rejected_clip_cancels_its_tasks_and_cannot_block_the_queue(self):
        _, clip = self.ready_clip(now=0)
        self.db.review(clip, {"action": "regenerate"}, now=1)
        self.db.review(clip, {"action": "reject"}, now=2)
        self.assertIsNone(self.db.claim_task(now=3))

    def test_orphan_task_is_skipped(self):
        _, clip = self.ready_clip(now=0)
        self.db.review(clip, {"action": "regenerate"}, now=1)
        with self.db.conn() as c:
            c.execute("pragma foreign_keys=off")
            c.execute("delete from clips where id=?", (clip,))
        self.db.create_job(self.params, now=2)
        self.assertEqual(self.db.claim_task(now=3)["kind"], "process")

    def test_late_failure_does_not_overwrite_rejection(self):
        _, clip = self.ready_clip(now=0)
        self.db.review(clip, {"action": "edit", "edit": {"hook": "x"}}, now=1)
        task = self.db.claim_task(now=2)
        self.db.review(clip, {"action": "reject"}, now=3)
        with self.assertRaises(KeyError):  # cancelled, so the lease no longer works
            self.db.fail_task(task["id"], task["lease"], "boom", "x")
        self.assertEqual(self.db.get_clip(clip)["status"], "rejected")

    def test_edit_after_approve_cancels_the_old_final_render(self):
        _, clip = self.ready_clip()
        self.db.review(clip, {"action": "approve"})
        old = self.db.claim_task()
        self.db.review(clip, {"action": "edit", "edit": {"hook": "baru"}})
        with self.assertRaises(KeyError):
            self.db.complete_task(old["id"], old["lease"], {})
        new = self.db.claim_task()
        self.assertFalse(new["payload"]["final"])
        self.db.mark_file(clip, "preview.mp4")
        self.db.complete_task(new["id"], new["lease"], {clip: {"clipspec": {"v": 2}}})
        got = self.db.get_clip(clip)
        self.assertEqual((got["status"], got["files"], got["version"]), ("ready_for_review", ["preview.mp4"], 2))

    def test_render_completion_needs_its_output(self):
        _, clip = self.ready_clip()
        self.db.review(clip, {"action": "approve"})
        task = self.db.claim_task()
        self.db.complete_task(task["id"], task["lease"], {})  # no final.mp4 uploaded
        got = self.db.get_clip(clip)
        self.assertEqual((got["status"], got["error_msg"] is not None), ("render_failed", True))
        self.db.review(clip, {"action": "edit", "edit": {"hook": "ulang"}})
        task = self.db.claim_task()
        self.db.complete_task(task["id"], task["lease"], {clip: {"clipspec": {}}})  # no new preview
        self.assertEqual(self.db.get_clip(clip)["status"], "render_failed")

    def test_edit_render_must_return_clipspec(self):
        _, clip = self.ready_clip()
        self.db.review(clip, {"action": "edit", "edit": {"hook": "baru"}})
        task = self.db.claim_task()
        self.db.mark_file(clip, "preview.mp4")
        self.db.complete_task(task["id"], task["lease"], {})
        self.assertEqual(self.db.get_clip(clip)["status"], "render_failed")

    def test_updates_cannot_touch_other_clips(self):
        job, task = self.claimed_process()
        a = self.db.add_clip(task["id"], task["lease"], {"title": "A", "hook": "ha"})
        b = self.db.add_clip(task["id"], task["lease"], {"title": "B", "hook": "hb"})
        for clip in (a, b):
            self.db.mark_file(clip, "preview.mp4")
        self.db.complete_task(task["id"], task["lease"], {})
        self.db.review(a, {"action": "regenerate"})
        regen = self.db.claim_task()
        self.db.mark_file(a, "preview.mp4")
        self.db.complete_task(regen["id"], regen["lease"], {b: {"hook": "diubah"}, a: {"hook": "ok"}})
        self.assertEqual((self.db.get_clip(a)["hook"], self.db.get_clip(b)["hook"]), ("ok", "hb"))

    def test_list_jobs_omits_clipspec(self):
        _, task = self.claimed_process()
        clip = self.db.add_clip(task["id"], task["lease"], {"title": "k", "clipspec": {"big": "x" * 1000}})
        self.assertEqual(self.db.list_jobs()[0]["clips"][0]["clipspec"], {})

    def test_create_job_enforces_the_cap_atomically(self):
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.db.create_job(self.params, cap=3)))
                   for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sum(r is not None for r in results), 3)

    def test_retry_failed_job(self):
        job, task = self.claimed_process()
        self.db.fail_task(task["id"], task["lease"], "fetch_error", "x")
        self.assertTrue(self.db.retry_job(job))
        got = self.db.get_job(job)
        self.assertEqual((got["status"], got["error_code"]), ("queued", None))
        self.assertEqual(self.db.claim_task()["job_id"], job)
        self.assertFalse(self.db.retry_job(job))  # not failed anymore: no duplicate task
        self.assertFalse(self.db.retry_job("nope12345"))

    def test_clip_count_per_job_is_capped(self):
        _, task = self.claimed_process()
        for _ in range(klip_db.MAX_CLIPS_PER_JOB):
            self.db.add_clip(task["id"], task["lease"], {"title": "k"})
        with self.assertRaises(ValueError):
            self.db.add_clip(task["id"], task["lease"], {"title": "terlalu banyak"})

    def test_review_rejects_a_stale_version(self):
        _, clip = self.ready_clip()
        with self.assertRaises(klip_db.Conflict):
            self.db.review(clip, {"action": "approve", "version": 9})
        self.assertEqual(self.db.get_clip(clip)["status"], "ready_for_review")
        self.db.review(clip, {"action": "approve", "version": 1})

    def test_final_render_cannot_change_reviewed_text(self):
        _, clip = self.ready_clip()
        self.db.review(clip, {"action": "approve"})
        task = self.db.claim_task()
        self.db.mark_file(clip, "final.mp4")
        self.db.complete_task(task["id"], task["lease"], {clip: {"hook": "diam-diam diganti", "lines": [
            {"id": "l1", "text": "lain", "start": 0, "end": 1}]}})
        got = self.db.get_clip(clip)
        self.assertEqual((got["hook"], got["lines"][0]["text"]), ("h", "halo"))

    def test_publish_runs_the_move_inside_the_lease_check(self):
        _, task = self.claimed_process()
        clip = self.db.add_clip(task["id"], task["lease"], {"title": "k"})
        moved = []
        self.db.publish_file(task["id"], task["lease"], clip, "preview.mp4", lambda: moved.append(1))
        self.assertEqual(moved, [1])
        with self.assertRaises(KeyError):
            self.db.publish_file(task["id"], "salah", clip, "thumb.jpg", lambda: moved.append(2))
        self.assertEqual(moved, [1])  # a stale lease never reaches the file move

    def test_count_active_jobs(self):
        self.db.create_job(self.params)
        self.assertEqual(self.db.count_active_jobs(), 1)
        self.ready_clip()
        self.assertEqual(self.db.count_active_jobs(), 1)  # the first job is still queued, the second is done


if __name__ == "__main__":
    unittest.main()
