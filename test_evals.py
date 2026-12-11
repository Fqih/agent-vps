import json
import tempfile
import unittest
import urllib.error
from io import BytesIO
from pathlib import Path
from unittest import mock

from modelhub import evals, rank, store


class Upstream(BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(code, body):
    return urllib.error.HTTPError("http://router", code, "err", {}, BytesIO(body))


def reply(text):
    return Upstream(json.dumps({"choices": [{"message": {"content": text}}]}).encode())


class Checks(unittest.TestCase):
    def test_every_item_has_a_passing_reference_answer(self):
        for item in evals.ITEMS:
            with self.subTest(item=item["id"]):
                self.assertTrue(evals.grade(item, item["example"]))

    def test_answer_line_parsing(self):
        item = next(i for i in evals.ITEMS if i["id"] == "pens")
        self.assertTrue(evals.grade(item, "Hitung dulu...\nANSWER: Rp 47.000"))
        self.assertTrue(evals.grade(item, "**ANSWER:** 47000"))
        self.assertTrue(evals.grade(item, "ANSWER: 40000\nwait\nANSWER: 47,000"))  # last answer wins
        self.assertFalse(evals.grade(item, "47000"))  # no answer line
        self.assertFalse(evals.grade(item, "ANSWER: 4700"))

    def test_format_items_are_strict(self):
        words = next(i for i in evals.ITEMS if i["id"] == "three_words")
        self.assertFalse(evals.grade(words, "Red, yellow, blue."))
        self.assertFalse(evals.grade(words, "red yellow"))
        self.assertFalse(evals.grade(words, "green cyan magenta"))
        self.assertTrue(evals.grade(words, "red yellow blue"))
        js = next(i for i in evals.ITEMS if i["id"] == "json")
        self.assertFalse(evals.grade(js, '```json\n{"city": "Bandung", "year": 1810}\n```'))
        self.assertFalse(evals.grade(js, '{"city": "Bandung", "year": "1810"}'))

    def test_thinking_blocks_are_ignored(self):
        item = next(i for i in evals.ITEMS if i["id"] == "three_words")
        self.assertTrue(evals.grade(item, "<think>maybe Red, Blue</think>\nred yellow blue"))


class Run(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        patcher = mock.patch.object(store, "STATE_DIR", Path(self.dir))
        patcher.start()
        self.addCleanup(patcher.stop)
        sleep = mock.patch.object(evals.time, "sleep", lambda s: None)
        sleep.start()
        self.addCleanup(sleep.stop)

    def test_scores_and_saves(self):
        answers = {evals.prompt_for(i): i["example"] for i in evals.ITEMS}
        wrong = evals.prompt_for(evals.ITEMS[0])

        def router(cfg, path, body, timeout=0):
            prompt = body["messages"][-1]["content"]
            return reply("ANSWER: nope" if prompt == wrong else answers[prompt])

        with mock.patch.object(evals, "router", router):
            result = evals.evaluate({}, "x/model")
        self.assertEqual(result["correct"], len(evals.ITEMS) - 1)
        self.assertEqual(result["failed"], [evals.ITEMS[0]["id"]])
        self.assertAlmostEqual(result["score"], 100 * (len(evals.ITEMS) - 1) / len(evals.ITEMS), places=1)

    def test_too_many_errors_gives_no_score(self):
        def router(cfg, path, body, timeout=0):
            raise OSError("down")

        with mock.patch.object(evals, "router", router):
            self.assertIsNone(evals.evaluate({}, "x/model"))

    def test_drops_temperature_when_model_rejects_it(self):
        bodies = []

        def router(cfg, path, body, timeout=0):
            bodies.append(dict(body))
            if "temperature" in body:
                raise http_error(400, b"Unsupported parameter: 'temperature' is not supported with this model.")
            return reply("ANSWER: 4")

        with mock.patch.object(evals, "router", router):
            self.assertEqual(evals.ask({}, "gh/nano", "q"), "ANSWER: 4")
        self.assertEqual(["temperature" in b for b in bodies], [True, False])

    def test_waits_out_rate_limits(self):
        calls = []

        def router(cfg, path, body, timeout=0):
            calls.append(1)
            if len(calls) < 3:
                raise http_error(429, b"Too Many Requests")
            return reply("ANSWER: 4")

        with mock.patch.object(evals, "router", router):
            self.assertEqual(evals.ask({}, "oc/free", "q"), "ANSWER: 4")
        self.assertEqual(len(calls), 3)

    def test_gives_up_after_repeated_rate_limits(self):
        def router(cfg, path, body, timeout=0):
            raise http_error(429, b"Too Many Requests")

        with mock.patch.object(evals, "router", router), self.assertRaises(urllib.error.HTTPError):
            evals.ask({}, "oc/free", "q")

    def test_due_skips_aa_rated_and_fresh(self):
        models = [{"id": "a/rated", "chat": True}, {"id": "b/new", "chat": True}, {"id": "c/fresh", "chat": True},
                  {"id": "d/sick", "chat": True}]
        health = {"a/rated": {"ok": True}, "b/new": {"ok": True}, "c/fresh": {"ok": True}, "d/sick": {"ok": False}}
        done = {"c/fresh": {"at": 1000}}
        with mock.patch.object(rank, "match", lambda mid, s, m: {"score": 50} if mid == "a/rated" else None):
            self.assertEqual(evals.due(models, health, done, now=2000), ["b/new"])
            self.assertEqual(evals.due(models, health, done, now=2000, include_rated=True), ["a/rated", "b/new"])
            self.assertEqual(evals.due(models, health, done, now=1000 + 31 * 86400), ["b/new", "c/fresh"])


class Annotate(unittest.TestCase):
    def test_arka_score_fills_gaps_with_its_own_tiers(self):
        aa = {"scores": {"m1": {"score": 60.0, "name": "M1"}, "m2": {"score": 30.0, "name": "M2"}}}
        arka = {"x/m3": {"score": 90.0, "correct": 18, "total": 20, "at": 1}, "x/m4": {"score": 45.0, "at": 1}}
        models = [{"id": "x/m1"}, {"id": "x/m2"}, {"id": "x/m3"}, {"id": "x/m4"}, {"id": "x/m5"}]
        loads = {"aa.json": aa, "aa-map.json": {}, "arka-eval.json": arka}
        with mock.patch.object(store, "load", lambda name, default: loads.get(name, default)):
            out, meta = rank.annotate(models)
        by = {m["id"]: m for m in out}
        self.assertEqual((by["x/m1"]["aa"]["tier"], by["x/m1"]["aa"]["share"]), ("S", 1.0))
        self.assertEqual(by["x/m2"]["aa"]["share"], 0.5)
        self.assertEqual((by["x/m3"]["arka"]["tier"], by["x/m3"]["arka"]["share"]), ("S", 1.0))
        self.assertEqual(by["x/m4"]["arka"]["tier"], "B")
        self.assertIsNone(by["x/m5"]["arka"])
        self.assertEqual(meta["arka_items"], len(evals.ITEMS))


if __name__ == "__main__":
    unittest.main()
