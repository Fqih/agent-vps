import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from io import BytesIO
from unittest import mock

from modelhub import server, studio

PNG = "data:image/png;base64,iVBORw0KGgo="


class ImageRequest(unittest.TestCase):
    def test_generate(self):
        self.assertEqual(studio.image_request({"model": studio.MODELS[0], "prompt": " kucing "}),
                         {"model": studio.MODELS[0], "prompt": "kucing", "n": 1, "size": "1024x1024"})

    def test_revision_carries_image(self):
        req = studio.image_request({"model": studio.MODELS[1], "prompt": "jadikan malam", "image": PNG,
                                    "size": "1536x1024"})
        self.assertEqual((req["image"], req["size"]), (PNG, "1536x1024"))

    def test_rejects_bad_input(self):
        for body in ({"model": "cc/claude-sonnet-5", "prompt": "x"}, {"model": studio.MODELS[0], "prompt": "  "},
                     {"model": studio.MODELS[0], "prompt": "x", "size": "99x99"},
                     {"model": studio.MODELS[0], "prompt": "x", "image": "http://evil/a.png"},
                     {"model": studio.MODELS[0], "prompt": "x" * (studio.MAX_PROMPT + 1)}, []):
            with self.assertRaises(ValueError):
                studio.image_request(body)

    def test_first_image(self):
        self.assertEqual(studio.first_image({"data": [{"b64_json": "QUJD"}]}), "data:image/png;base64,QUJD")
        with self.assertRaisesRegex(ValueError, "ditolak"):
            studio.first_image({"data": [{"b64_json": "", "revised_prompt": "ditolak"}]})

    def test_router_error_explains_account_verification(self):
        detail = json.dumps({"error": {"message": "[antigravity/gemini-3.1-flash-image] [403]: "
                                       '{"error": {"status": "PERMISSION_DENIED", "reason": "VALIDATION_REQUIRED"}}'}})
        text = studio.router_error("ag/gemini-3.1-flash-image", 403, detail)
        self.assertIn("verifikasi", text)
        self.assertIn("9Router", text)
        self.assertNotIn("PERMISSION_DENIED", text)

    def test_router_error_explains_quota(self):
        self.assertIn("Kuota", studio.router_error("cx/gpt-image-2", 429, '{"error": {"message": "rate limited"}}'))

    def test_router_error_keeps_short_message(self):
        self.assertEqual(studio.router_error("cx/gpt-image-2", 400, '{"error": {"message": "bad size"}}'),
                         "9Router 400: bad size")
        self.assertEqual(studio.router_error("cx/gpt-image-2", 500, "x" * 900), "9Router 500: " + "x" * 300)


class Route(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(server, "router", self.fake_router)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.calls = []
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.httpd.cfg = {"base_url": "http://router/v1", "api_key": "server-key"}
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/api/studio/image"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def fake_router(self, cfg, path, body=None, timeout=30, key=None):
        self.calls.append((path, body))
        return BytesIO(json.dumps({"data": [{"b64_json": "QUJD"}]}).encode())

    def post(self, body):
        data = json.dumps(body).encode()
        return urllib.request.urlopen(urllib.request.Request(
            self.url, data=data, headers={"Content-Type": "application/json"}), timeout=5)

    def test_relays_large_revision(self):
        big = "data:image/png;base64," + "A" * 3_000_000  # well past the 200 KB chat limit
        reply = json.loads(self.post({"model": studio.MODELS[1], "prompt": "tambah bulan", "image": big}).read())
        self.assertEqual(reply["image"], "data:image/png;base64,QUJD")
        self.assertEqual(self.calls[0][0], "/images/generations")
        self.assertEqual(len(self.calls[0][1]["image"]), len(big))

    def test_rejects_unknown_model(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.post({"model": "cc/claude-sonnet-5", "prompt": "x"})
        self.assertEqual(ctx.exception.code, 400)
        self.assertEqual(self.calls, [])

    def test_lists_models(self):
        with urllib.request.urlopen(self.url.replace("/image", ""), timeout=5) as resp:
            self.assertEqual(json.loads(resp.read())["models"], list(studio.MODELS))

    def test_serves_page(self):
        with urllib.request.urlopen(self.url.replace("/api/studio/image", "/studio"), timeout=5) as resp:
            self.assertIn(b"Arka Studio", resp.read())

    def test_serves_code_studio_script(self):
        with urllib.request.urlopen(self.url.replace("/api/studio/image", "/studio-code.js"), timeout=5) as resp:
            self.assertIn("javascript", resp.headers["Content-Type"])
            self.assertIn(b"renderFrame", resp.read())


if __name__ == "__main__":
    unittest.main()
