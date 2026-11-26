import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from unittest import mock

from modelhub import arka, server

MODELS = [{"id": i, "chat": True} for i in ("cc/claude-sonnet-5", "ag/gemini-3.8-flash", "cx/gpt-6.1-sol")]


class Upstream(BytesIO):
    def __init__(self, lines):
        super().__init__(b"".join(lines))

    def __iter__(self):
        return iter(self.getvalue().splitlines(keepends=True))


def http_error(code):
    return urllib.error.HTTPError("http://router", code, "err", {}, BytesIO(b'{"error":"x"}'))


class Resolve(unittest.TestCase):
    def setUp(self):
        self.persona = Path(tempfile.mkdtemp()) / "persona.md"
        self.persona.write_text("Kamu Arka.")
        patcher = mock.patch.multiple(arka, PERSONA=self.persona,
                                      CHAIN=["cx/gpt-6.1-sol", "gone/model", "ag/gemini-3.8-flash"])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_targets_follow_chain_and_pinned_model(self):
        self.assertEqual(arka.targets("arka", MODELS), ["cx/gpt-6.1-sol", "ag/gemini-3.8-flash"])
        self.assertEqual(arka.targets("arka/cc/claude-sonnet-5", MODELS), ["cc/claude-sonnet-5"])
        for bad in ("cc/claude-sonnet-5", "arka/nope", "", None):
            with self.assertRaises(ValueError):
                arka.targets(bad, MODELS)

    def test_prepare_puts_persona_first_and_keeps_client_system(self):
        body = {"model": "arka", "stream": True, "temperature": 0.3, "user": "drop me",
                "messages": [{"role": "system", "content": "Mode review."}, {"role": "user", "content": "hai"}]}
        out = arka.prepare(body, "cx/gpt-6.1-sol")
        self.assertEqual(out["model"], "cx/gpt-6.1-sol")
        self.assertEqual(out["messages"][0], {"role": "system", "content": "Kamu Arka.\n\nMode review."})
        self.assertEqual(out["messages"][1:], [{"role": "user", "content": "hai"}])
        self.assertEqual((out["stream"], out["temperature"]), (True, 0.3))
        self.assertNotIn("user", out)

    def test_missing_persona_falls_back(self):
        self.persona.unlink()
        out = arka.prepare({"messages": [{"role": "user", "content": "x"}]}, "m")
        self.assertIn("Arka", out["messages"][0]["content"])
        self.assertIs(out["stream"], False)

    def test_secrets_keep_only_safe_models(self):
        msgs = [{"role": "user", "content": "password: hunter2xx"}]
        self.assertEqual(arka.safe_targets(["ag/gemini-3.8-flash", "cx/gpt-6.1-sol"], msgs), ["cx/gpt-6.1-sol"])
        self.assertEqual(arka.safe_targets(["ag/gemini-3.8-flash"], msgs), [])
        plain = [{"role": "user", "content": [{"type": "text", "text": "halo"}]}]
        self.assertEqual(arka.safe_targets(["ag/gemini-3.8-flash"], plain), ["ag/gemini-3.8-flash"])

    def test_bad_messages(self):
        for msgs in (None, [], [{"role": "robot"}], ["x"]):
            with self.assertRaises(ValueError):
                arka.prepare({"messages": msgs}, "m")


class Gateway(unittest.TestCase):
    def setUp(self):
        persona = Path(tempfile.mkdtemp()) / "persona.md"
        persona.write_text("Kamu Arka.")
        for patcher in (mock.patch.multiple(arka, PERSONA=persona, CHAIN=["ag/gemini-3.8-flash", "cx/gpt-6.1-sol"]),
                        mock.patch.object(server, "catalog", lambda cfg: MODELS),
                        mock.patch.object(server, "router", self.fake_router)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.calls, self.fail = [], {}
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.httpd.cfg = {"base_url": "http://router/v1", "api_key": "server-key"}
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_port}/v1"

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def fake_router(self, cfg, path, body=None, timeout=30, key=None):
        self.calls.append((body["model"], key))
        if body["model"] in self.fail:
            raise http_error(self.fail[body["model"]])
        if body.get("stream"):
            return Upstream([b'data: {"choices":[{"delta":{"content":"hai"}}]}\n', b"data: [DONE]\n"])
        return Upstream([json.dumps({"model": body["model"], "choices": [{"message": {"content": "hai"}}]}).encode()])

    def request(self, path, body=None, key="client-key"):
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        data = json.dumps(body).encode() if body is not None else None
        return urllib.request.urlopen(urllib.request.Request(self.base + path, data=data, headers=headers), timeout=5)

    def chat(self, **extra):
        return self.request("/chat/completions", {"model": "arka", "messages": [{"role": "user", "content": "hai"}],
                                                  **extra})

    def test_models_lists_arka(self):
        ids = [m["id"] for m in json.loads(self.request("/models").read())["data"]]
        self.assertEqual(ids[0], "arka")
        self.assertIn("arka/cx/gpt-6.1-sol", ids)

    def test_needs_bearer_key(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.request("/models", key=None)
        self.assertEqual(ctx.exception.code, 401)

    def test_forwards_client_key_and_falls_back(self):
        self.fail = {"ag/gemini-3.8-flash": 503}
        data = json.loads(self.chat().read())
        self.assertEqual(data["model"], "cx/gpt-6.1-sol")
        self.assertEqual(self.calls, [("ag/gemini-3.8-flash", "client-key"), ("cx/gpt-6.1-sol", "client-key")])

    def test_streams(self):
        resp = self.chat(stream=True)
        self.assertEqual(resp.headers["Content-Type"], "text/event-stream")
        self.assertIn(b"[DONE]", resp.read())

    def test_bad_key_stops_the_chain(self):
        self.fail = {"ag/gemini-3.8-flash": 401}
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.chat()
        self.assertEqual(ctx.exception.code, 401)
        self.assertEqual(len(self.calls), 1)

    def test_all_down_is_502(self):
        self.fail = {"ag/gemini-3.8-flash": 503, "cx/gpt-6.1-sol": 429}
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.chat()
        self.assertEqual(ctx.exception.code, 502)
        self.assertIn("cx/gpt-6.1-sol", json.loads(ctx.exception.read())["error"]["message"])

    def test_secret_skips_unsafe_models(self):
        self.request("/chat/completions", {"model": "arka", "messages": [{"role": "user", "content": "password: hunter2xx"}]})
        self.assertEqual([c[0] for c in self.calls], ["cx/gpt-6.1-sol"])


if __name__ == "__main__":
    unittest.main()
