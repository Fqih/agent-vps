import unittest

import otomatis_pipe as op


def user(content):
    return {"role": "user", "content": content}


class RouteTest(unittest.TestCase):
    def test_secrets_stay_on_first_party_models_for_the_whole_chat(self):
        history = [user("ini .env saya: OPENAI_API_KEY=sk-abc123def456ghi"), {"role": "assistant", "content": "ok"},  # gitleaks:allow
                   user("halo")]
        label, spec = op.route(history)
        self.assertEqual(label, "rahasia")
        self.assertTrue(all(m.split("/")[0] in ("cc", "cx") for m in spec.split(";")), spec)

    def test_images_go_to_vision_models(self):
        msg = user([{"type": "text", "text": "ini apa"}, {"type": "image_url", "image_url": {"url": "data:x"}}])
        self.assertEqual(op.route([msg])[0], "gambar")

    def test_code_goes_to_claude_first(self):
        for text in ("```py\nprint(1)\n```", "Traceback (most recent call last): KeyError", "kenapa query sql ini lambat"):
            label, spec = op.route([user(text)])
            self.assertEqual(label, "kode", text)
            self.assertTrue(spec.startswith("cc/"), spec)

    def test_short_questions_are_quick_and_long_ones_general(self):
        self.assertEqual(op.route([user("ibukota australia apa?")])[0], "cepat")
        self.assertEqual(op.route([user("tolong bandingkan strategi karier " * 20)])[0], "umum")

    def test_every_route_has_a_fallback(self):
        for spec in op.ROUTES.values():
            self.assertGreater(len(spec.split(";")), 1, spec)


if __name__ == "__main__":
    unittest.main()
