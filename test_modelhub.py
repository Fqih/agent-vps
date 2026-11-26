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

from http.server import BaseHTTPRequestHandler

from modelhub import guard, health, keys, owui, rank, server, store

RAW = [
    {"id": "ag/gemini-3.8-flash-low", "owned_by": "ag", "context_length": 1048576,
     "capabilities": {"vision": True, "reasoning": True, "tools": True}, "thinking_levels": ["low"]},
    {"id": "cc/claude-sonnet-5", "owned_by": "cc", "capabilities": {"contextWindow": 200000, "pdf": True}},
    {"id": "openai/gpt-4o-transcribe", "owned_by": "openai", "capabilities": {}},
    {"id": "flash-code", "owned_by": "combo", "capabilities": {"vision": True}},
    {"id": "kimi/k3.1-pro", "owned_by": "kimi"},
    {"id": "sk-sp/mystery-1", "owned_by": "sk-sp"},
]


class Describe(unittest.TestCase):
    def test_family_provider_and_caps(self):
        rows = {m["id"]: m for m in map(server.describe, RAW)}
        gem = rows["ag/gemini-3.8-flash-low"]
        self.assertEqual((gem["family"], gem["provider_label"], gem["name"], gem["context"]),
                         ("Gemini", "Antigravity", "gemini-3.8-flash-low", 1048576))
        self.assertEqual(gem["caps"], ["reasoning", "tools", "vision"])
        self.assertEqual(rows["cc/claude-sonnet-5"]["context"], 200000)
        self.assertFalse(rows["openai/gpt-4o-transcribe"]["chat"])
        self.assertEqual(rows["openai/gpt-4o-transcribe"]["family"], "Audio / image / video")
        self.assertEqual((rows["flash-code"]["family"], rows["flash-code"]["provider_label"]), ("Combos / auto", "9Router combo"))
        self.assertEqual(rows["kimi/k3.1-pro"]["family"], "Kimi")
        self.assertEqual([i for i, m in rows.items() if m["sensitive"]], ["cc/claude-sonnet-5"])
        self.assertEqual((rows["sk-sp/mystery-1"]["family"], rows["sk-sp/mystery-1"]["provider_label"]), ("Other", "sk-sp"))


class Rank(unittest.TestCase):
    scores = {"gpt-6-2-astra": {"score": 62.1, "name": "GPT-6.2 Astra"}, "claude-opus-5-5": {"score": 59.1, "name": "Opus"},
              "deepseek-v4-1-flash-1017": {"score": 32.6, "name": "DS"}, "kimi-k3-1-pro": {"score": 46.5, "name": "K"},
              "gemini-4-carbon": {"score": 60.0, "name": "G"}, "gpt-oss-120b": {"score": 3.8, "name": "oss"}}

    def score(self, model_id, manual=None):
        hit = rank.match(model_id, self.scores, manual or {})
        return hit and (hit["slug"], hit["approx"])

    def test_matches_9router_ids_to_aa_slugs(self):
        self.assertEqual(self.score("cx/gpt-6.2-astra[1m]"), ("gpt-6-2-astra", False))
        self.assertEqual(self.score("openai/gpt-6.2-astra"), ("gpt-6-2-astra", False))
        self.assertEqual(self.score("oc/deepseek-v4.1-flash-free"), ("deepseek-v4-1-flash-1017", False))
        self.assertEqual(self.score("kimi/k3.1-pro"), ("kimi-k3-1-pro", False))
        self.assertEqual(self.score("ollama/gpt-oss:120b"), ("gpt-oss-120b", False))
        self.assertEqual(self.score("ag/gemini-4-carbon-high"), ("gemini-4-carbon", True))
        self.assertEqual(self.score("ag/claude-opus-5-5-max"), ("claude-opus-5-5", True))
        self.assertIsNone(self.score("nc/glm-5.3-flash-abliterated"))  # fine-tunes are a different model
        self.assertEqual(self.score("sk-sp/mystery-1", {"sk-sp/mystery-1": "gpt-oss-120b"}), ("gpt-oss-120b", False))

    def test_tiers_are_relative_to_the_best_model(self):
        self.assertEqual([rank.tier(s, 60) for s in (60, 51, 42, 30, 18, 17, None)], ["S", "S", "A", "B", "C", "D", "?"])


class Guard(unittest.TestCase):
    def test_finds_secrets_but_not_plain_text(self):
        self.assertEqual(guard.find_secrets("halo, tolong ringkas artikel ini tentang 2026"), [])
        self.assertEqual(guard.find_secrets("key sk-" + "a" * 30), ["API key/token"])
        self.assertEqual(guard.find_secrets("password: hunter22"), ["password"])
        self.assertEqual(guard.find_secrets("NIK 3174012508990001"), ["NIK"])
        self.assertEqual(guard.find_secrets("kartu 4111 1111 1111 1111"), ["nomor kartu"])
        self.assertEqual(guard.find_secrets("order 4111 1111 1111 1112"), [])  # fails Luhn

    def test_portal_filter_blocks_only_unsafe_models(self):
        body = {"messages": [{"role": "user", "content": [{"type": "text", "text": "password=hunter22"}]}]}
        self.assertIs(guard.Filter().inlet(dict(body, model="cc/claude-opus-5-5"))["model"], "cc/claude-opus-5-5")
        with self.assertRaises(Exception):
            guard.Filter().inlet(dict(body, model="ag/gemini-4-neon"))

    def test_install_rewrites_allowlist(self):
        calls = []

        def api(key, method, path, body=None):
            calls.append((method, path, body))
            if method == "GET":
                raise urllib.error.HTTPError(path, 401, "not found", {}, None)
            return {"id": "sensitive_guard", "is_active": False, "is_global": False}

        with mock.patch.object(owui, "api", api):
            owui.install_guard("k", ("cc",))
        source = next(b for m, p, b in calls if p == "/api/v1/functions/create")["content"]
        self.assertIn("SENSITIVE_PREFIXES = ('cc/',)", source)
        self.assertEqual([p for m, p, b in calls][-2:], ["/api/v1/functions/id/sensitive_guard/toggle",
                                                         "/api/v1/functions/id/sensitive_guard/toggle/global"])


class FakeDashboard(BaseHTTPRequestHandler):
    """9Router dashboard stand-in: /api/keys needs the session cookie from /api/auth/login."""
    created = []

    def log_message(self, *a):
        pass

    def reply(self, code, data, cookie=None):
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/auth/login":
            if body["password"] != "pw":
                return self.reply(401, {"error": "Invalid password"})
            return self.reply(200, {"success": True}, "auth_token=t; Path=/; HttpOnly")
        if "auth_token=t" not in (self.headers.get("Cookie") or ""):
            return self.reply(401, {"error": "Unauthorized"})
        self.created.append(body["name"])
        return self.reply(201, {"key": "sk-9r-abcdefghijklmnop1234", "name": body["name"], "id": "k1"})

    def do_GET(self):
        if "auth_token=t" not in (self.headers.get("Cookie") or ""):
            return self.reply(401, {"error": "Unauthorized"})
        return self.reply(200, {"keys": [{"id": "k1", "name": "app", "key": "sk-9r-abcdefghijklmnop1234"}]})


class Keys(unittest.TestCase):
    def setUp(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), FakeDashboard)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        patcher = mock.patch.object(keys, "ROUTER_ROOT", f"http://127.0.0.1:{self.httpd.server_port}")
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def test_login_then_list_masked_and_create(self):
        self.assertEqual(keys.list_keys("pw"), [{"id": "k1", "name": "app", "key": "sk-9r-…1234", "created_at": None}])
        self.assertEqual(keys.create_key("pw", "laptop script")["key"], "sk-9r-abcdefghijklmnop1234")
        self.assertEqual(FakeDashboard.created[-1], "laptop script")

    def test_bad_password_and_bad_name(self):
        with self.assertRaises(keys.LoginFailed):
            keys.list_keys("wrong")
        with self.assertRaises(ValueError):
            keys.create_key("pw", "<script>")


class Validate(unittest.TestCase):
    models = [server.describe(m) for m in RAW]

    def ok(self, **body):
        return server.validate(dict({"model": "ag/gemini-3.8-flash-low",
                                     "messages": [{"role": "user", "content": "hi"}]}, **body), self.models)

    def test_forwards_clean_streaming_request(self):
        out = self.ok(temperature=5, max_tokens=99999, extra="ignored")
        self.assertEqual(out["temperature"], 2.0)
        self.assertEqual(out["max_tokens"], server.MAX_TOKENS)
        self.assertTrue(out["stream"])
        self.assertNotIn("extra", out)

    def test_sensitive_mode_and_secret_check(self):
        with self.assertRaises(ValueError):
            self.ok(mode="sensitive")  # ag/ is not on the allowlist
        self.assertEqual(self.ok(model="cc/claude-sonnet-5", mode="sensitive")["model"], "cc/claude-sonnet-5")
        secret = [{"role": "user", "content": "password: hunter22"}]
        with self.assertRaises(server.SecretsFound) as ctx:
            self.ok(messages=secret)
        self.assertEqual(ctx.exception.kinds, ["password"])
        self.assertTrue(self.ok(messages=secret, allow_secrets=True)["stream"])
        self.assertTrue(self.ok(model="cc/claude-sonnet-5", messages=secret)["stream"])

    def test_reasoning_effort_only_when_the_model_lists_it(self):
        self.assertEqual(self.ok(reasoning_effort="low")["reasoning_effort"], "low")
        self.assertNotIn("reasoning_effort", self.ok(reasoning_effort="max"))
        self.assertNotIn("reasoning_effort", self.ok(model="cc/claude-sonnet-5", reasoning_effort="low"))

    def test_open_chat_retries_without_rejected_temperature(self):
        sent = []

        def router(cfg, path, body=None, timeout=30, key=None):
            sent.append(dict(body))
            if "temperature" in body:
                raise urllib.error.HTTPError("u", 400, "bad", {}, BytesIO(b"'temperature' is not supported"))
            return "stream"

        with mock.patch.object(server, "router", router):
            self.assertEqual(server.open_chat({}, {"model": "m", "temperature": 0.7}), "stream")
        self.assertEqual(sent, [{"model": "m", "temperature": 0.7}, {"model": "m"}])

        def down(cfg, path, body=None, timeout=30, key=None):
            raise urllib.error.HTTPError("u", 503, "x", {}, BytesIO(b"overloaded"))

        with mock.patch.object(server, "router", down), self.assertRaises(urllib.error.HTTPError) as ctx:
            server.open_chat({}, {"model": "m", "temperature": 0.7})
        self.assertEqual(ctx.exception.msg, "overloaded")

    def test_rejects_bad_input(self):
        for body in ({"model": "nope"}, {"model": "openai/gpt-4o-transcribe"}, {"messages": []},
                     {"messages": [{"role": "tool", "content": "x"}]}, {"messages": [{"role": "user", "content": 1}]},
                     {"messages": [{"role": "user", "content": "x" * (server.MAX_PROMPT_CHARS + 1)}]}):
            with self.assertRaises(ValueError):
                self.ok(**body)


class FakeUpstream:
    def __init__(self, lines):
        self.lines = lines

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        return iter(self.lines)

    def read(self):
        return json.dumps({"data": RAW}).encode()


def temp_state(test):
    patcher = mock.patch.object(store, "STATE_DIR", Path(tempfile.mkdtemp()))
    patcher.start()
    test.addCleanup(patcher.stop)


class Health(unittest.TestCase):
    def setUp(self):
        temp_state(self)
        self.models = [server.describe(m) for m in RAW]

    def run_check(self, failing, key="k"):
        def probe(cfg, model_id):
            return {"ok": False, "error": "HTTP 403"} if model_id in failing else {"ok": True, "ms": 120}
        with mock.patch.object(health, "probe", probe), \
                mock.patch.object(owui, "sync_hidden", return_value={"created": sorted(failing), "toggled": []}) as sync:
            results = health.run({}, self.models, key, pause=0)
        return results, sync

    def test_records_chat_models_and_syncs_portal(self):
        results, sync = self.run_check({"kimi/k3.1-pro"})
        self.assertNotIn("openai/gpt-4o-transcribe", results)  # not a chat model, never probed
        self.assertEqual(store.load("health.json", {})["results"]["kimi/k3.1-pro"]["ok"], False)
        self.assertEqual(sync.call_args.args[1], {"kimi/k3.1-pro"})
        self.assertEqual(store.load("owui.json", {})["created"], ["kimi/k3.1-pro"])

    def test_outage_leaves_portal_alone(self):
        _, sync = self.run_check({m["id"] for m in self.models})
        sync.assert_not_called()

    def test_no_key_no_sync(self):
        _, sync = self.run_check(set(), key="")
        sync.assert_not_called()

    def test_recheck_merges_only_given_models(self):
        store.save("health.json", {"checked_at": 5, "results": {
            "cc/claude-sonnet-5": {"ok": False, "error": "HTTP 401"}, "kimi/k3.1-pro": {"ok": True, "ms": 9}}})
        done = []
        with mock.patch.object(health, "probe", return_value={"ok": True, "ms": 50}) as probe:
            health.recheck({}, ["cc/claude-sonnet-5"], "", pause=0, progress=done.append)
        probe.assert_called_once_with({}, "cc/claude-sonnet-5")
        saved = store.load("health.json", {})
        self.assertEqual((saved["checked_at"], done), (5, [1]))
        self.assertTrue(saved["results"]["cc/claude-sonnet-5"]["ok"])
        self.assertEqual(saved["results"]["kimi/k3.1-pro"], {"ok": True, "ms": 9})


class PortalSync(unittest.TestCase):
    def test_hides_and_restores_only_what_it_touched(self):
        rows = [{"id": "a", "is_active": True}, {"id": "mine", "is_active": False}, {"id": "manual", "is_active": False},
                {"id": "off", "is_active": False}]
        calls = []

        def api(key, method, path, body=None):
            calls.append((method, path, body))
            return rows if path == "/api/v1/models/base" else True

        with mock.patch.object(owui, "api", api):
            managed = owui.sync_hidden("k", {"a", "new", "manual"}, {"created": ["mine"], "toggled": ["off"]})
        self.assertEqual(managed, {"created": ["new"], "toggled": ["a"]})
        paths = [(m, p) for m, p, _ in calls]
        self.assertIn(("POST", "/api/v1/models/model/toggle?id=a"), paths)     # existing row switched off
        self.assertIn(("POST", "/api/v1/models/model/toggle?id=off"), paths)   # ours, recovered, back on
        self.assertIn(("POST", "/api/v1/models/model/delete"), paths)          # row we created, recovered
        imported = next(b for m, p, b in calls if p == "/api/v1/models/import")
        self.assertEqual([(r["id"], r["is_active"]) for r in imported["models"]], [("new", False)])
        self.assertNotIn(("POST", "/api/v1/models/model/toggle?id=manual"), paths)  # hidden by hand, left alone


class Http(unittest.TestCase):
    def setUp(self):
        temp_state(self)
        server._cache.update(at=0.0, models=[])
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.httpd.cfg = {"base_url": "http://router/v1", "api_key": "secret"}
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_port}"
        self.calls = []

        def fake_router(cfg, path, body=None, timeout=30):
            self.calls.append((path, body))
            if path == "/models":
                return FakeUpstream([])
            return FakeUpstream([b'data: {"choices":[{"delta":{"content":"he"}}]}\n', b"\n",
                                 b'data: {"choices":[{"delta":{"content":"llo"}}]}\n', b"data: [DONE]\n"])

        patcher = mock.patch.object(server, "router", fake_router)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def post(self, body, path="/api/chat", kind="application/json"):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), headers={"Content-Type": kind})
        return urllib.request.urlopen(req, timeout=5)

    def test_index_and_models(self):
        self.assertIn(b"Arka Hub", urllib.request.urlopen(self.base + "/", timeout=5).read())
        self.assertIn(b"<svg", urllib.request.urlopen(self.base + "/favicon.svg", timeout=5).read())
        self.assertIn(b"Sandbox", urllib.request.urlopen(self.base + "/try?model=cc%2Fclaude-sonnet-5", timeout=5).read())
        css = urllib.request.urlopen(self.base + "/hub.css", timeout=5)
        self.assertTrue(css.headers["Content-Type"].startswith("text/css"))
        data = json.loads(urllib.request.urlopen(self.base + "/api/models", timeout=5).read())
        self.assertEqual(len(data["models"]), len(RAW))
        self.assertNotIn("secret", json.dumps(data))
        urllib.request.urlopen(self.base + "/api/models", timeout=5)
        self.assertEqual([c[0] for c in self.calls], ["/models"])  # cached

    def test_chat_streams_tokens(self):
        body = self.post({"model": "cc/claude-sonnet-5", "messages": [{"role": "user", "content": "hi"}]}).read()
        self.assertIn(b'"he"', body)
        self.assertIn(b"[DONE]", body)
        self.assertEqual(self.calls[-1][1]["model"], "cc/claude-sonnet-5")

    def test_chat_rejects_unknown_model(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.post({"model": "x/y", "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual(ctx.exception.code, 400)

    def test_secret_prompt_gets_422(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.post({"model": "kimi/k3.1-pro", "messages": [{"role": "user", "content": "password: hunter22"}]})
        self.assertEqual((ctx.exception.code, json.loads(ctx.exception.read())["secrets"]), (422, ["password"]))

    def test_health_and_favorites_in_catalog(self):
        store.save("health.json", {"checked_at": 5, "results": {"kimi/k3.1-pro": {"ok": True, "ms": 9}}})
        store.save("aa.json", {"fetched_at": 7, "version": 5, "scores": {"kimi-k3-1-pro": {"score": 46.5, "name": "K"}}})
        with mock.patch.dict("os.environ", {"OWUI_API_KEY": ""}):
            saved = json.loads(self.post({"ids": ["kimi/k3.1-pro", "kimi/k3.1-pro"]}, "/api/favorites").read())
        self.assertEqual(saved, {"favorites": ["kimi/k3.1-pro"], "portal_sync": False})
        data = json.loads(urllib.request.urlopen(self.base + "/api/models", timeout=5).read())
        self.assertEqual(data["favorites"], ["kimi/k3.1-pro"])
        self.assertEqual(data["health_checked_at"], 5)
        rows = {m["id"]: m for m in data["models"]}
        self.assertEqual(rows["kimi/k3.1-pro"]["health"], {"ok": True, "ms": 9})
        self.assertIsNone(rows["cc/claude-sonnet-5"]["health"])
        self.assertEqual((rows["kimi/k3.1-pro"]["aa"]["tier"], data["aa"]["version"]), ("S", 5))
        self.assertEqual(data["sensitive_providers"], ["cc", "cx"])

    def test_recheck_probes_failing_routes_of_one_provider(self):
        store.save("health.json", {"results": {"cc/claude-sonnet-5": {"ok": False, "error": "HTTP 401"}}})
        started = threading.Event()
        with mock.patch.object(server, "run_recheck", side_effect=lambda cfg, ids: started.set()) as run:
            reply = json.loads(self.post({"provider": "cc"}, "/api/recheck").read())
            started.wait(2)
        server._recheck.update(provider=None, done=0, total=0)
        failing = [m["id"] for m in map(server.describe, RAW) if m["chat"] and m["provider"] == "cc"]
        self.assertEqual(reply["provider"], "cc")
        self.assertEqual(run.call_args.args[1], failing)  # cc routes with no passing result
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.post({"provider": "nope"}, "/api/recheck")
        self.assertEqual(ctx.exception.code, 400)

    def test_favorites_pin_in_portal_when_key_set(self):
        with mock.patch.dict("os.environ", {"OWUI_API_KEY": "k"}), mock.patch.object(owui, "set_pins") as pins:
            self.post({"ids": ["cc/claude-sonnet-5"]}, "/api/favorites").read()
            for _ in range(50):
                if pins.called:
                    break
                threading.Event().wait(0.02)
        pins.assert_called_once_with("k", ["cc/claude-sonnet-5"])

    def test_rejects_bad_favorites_and_non_json_posts(self):
        for body, path, kind, code in (({"ids": ["x/y"]}, "/api/favorites", "application/json", 400),
                                       ({"ids": "a"}, "/api/favorites", "application/json", 400),
                                       ({"ids": []}, "/api/favorites", "text/plain", 415),
                                       ({"model": "cc/claude-sonnet-5"}, "/api/chat", "application/x-www-form-urlencoded", 415)):
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self.post(body, path, kind)
            self.assertEqual(ctx.exception.code, code, (path, kind))

    def test_docs_and_keys_endpoints(self):
        self.assertIn(b"API key", urllib.request.urlopen(self.base + "/docs", timeout=5).read())
        with mock.patch.dict("os.environ", {"ROUTER_DASHBOARD_PASSWORD": ""}):
            self.assertEqual(json.loads(urllib.request.urlopen(self.base + "/api/keys", timeout=5).read()),
                             {"enabled": False, "keys": []})
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                self.post({"name": "x"}, "/api/keys")
            self.assertEqual(ctx.exception.code, 409)
        with mock.patch.dict("os.environ", {"ROUTER_DASHBOARD_PASSWORD": "pw"}), \
                mock.patch.object(keys, "create_key", return_value={"id": "k1", "name": "x", "key": "sk-full"}) as create:
            created = json.loads(self.post({"name": "x"}, "/api/keys").read())
        self.assertEqual((created["key"], create.call_args.args), ("sk-full", ("pw", "x")))

    def test_rejects_foreign_host(self):
        with mock.patch.object(server, "HOSTS", {"agent-vps"}):
            req = urllib.request.Request(self.base + "/api/keys", headers={"Host": "evil.example"})
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(ctx.exception.code, 403)
            req = urllib.request.Request(self.base + "/api/keys", headers={"Host": "agent-vps:8095"})
            self.assertEqual(urllib.request.urlopen(req, timeout=5).status, 200)

    def test_unknown_path(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(self.base + "/server.py", timeout=5)
        self.assertEqual(ctx.exception.code, 404)


if __name__ == "__main__":
    unittest.main()
