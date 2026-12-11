import unittest
from pathlib import Path

from modelhub import klip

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
        for header in ("bytes=1000-", "bytes=2000-3000", "bytes=5-2", "bytes=-0"):
            with self.assertRaises(ValueError, msg=header):
                klip.parse_range(header, 1000)


class Helpers(unittest.TestCase):
    def test_valid_id_and_slug(self):
        self.assertTrue(klip.valid_id("abc_DEF-123"))
        for bad in ("short", "../etc/passwd", "a" * 41, "abc def1", None, 12345678, "abcdef\n"):
            self.assertFalse(klip.valid_id(bad), bad)
        self.assertEqual(klip.slug("Kenapa Orang Nyerah?! 90%"), "kenapa-orang-nyerah-90")
        self.assertEqual(klip.slug("???"), "klip")
