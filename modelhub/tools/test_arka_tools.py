import json
import unittest
from unittest import mock

import baca_url
import kondisi
import lamaran


class PublicHostTest(unittest.TestCase):
    def test_blocks_private_loopback_and_tailnet(self):
        for host in ("127.0.0.1", "localhost", "10.0.0.5", "192.168.1.1", "100.77.2.103", "169.254.169.254", "::1"):
            self.assertFalse(baca_url.is_public_host(host), host)

    def test_allows_public(self):
        with mock.patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 0))]):
            self.assertTrue(baca_url.is_public_host("example.com"))

    def test_any_private_address_blocks(self):
        answers = [(2, 1, 6, "", ("93.184.216.34", 0)), (2, 1, 6, "", ("10.1.1.1", 0))]
        with mock.patch("socket.getaddrinfo", return_value=answers):
            self.assertFalse(baca_url.is_public_host("rebind.example"))


class HtmlTextTest(unittest.TestCase):
    def test_strips_scripts_styles_and_tags(self):
        html = ("<html><head><title>Judul</title><style>p{}</style><script>alert(1)</script></head>"
                "<body><nav>menu</nav><h1>Lowongan</h1><p>Gaji &amp; benefit</p></body></html>")
        title, text = baca_url.html_to_text(html)
        self.assertEqual(title, "Judul")
        self.assertIn("Lowongan", text)
        self.assertIn("Gaji & benefit", text)
        self.assertNotIn("alert", text)
        self.assertNotIn("p{}", text)


class BacaUrlToolTest(unittest.TestCase):
    def test_rejects_bad_scheme_and_private_target(self):
        tool = baca_url.Tools()
        self.assertIn("http", tool.baca_url("file:///etc/passwd"))
        self.assertIn("diblokir", tool.baca_url("http://127.0.0.1:20128/v1/models"))


class LamaranToolTest(unittest.TestCase):
    def test_calls_status_endpoint_with_token_and_filters(self):
        tool = lamaran.Tools()
        tool.valves.STATUS_TOKEN = "rahasia"
        seen = {}

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps([{"title": "ML", "company": "PT C", "status": "dilamar"}]).encode()

        def fake_urlopen(url, timeout):
            seen["url"] = url
            return Resp()

        with mock.patch("urllib.request.urlopen", fake_urlopen):
            out = tool.daftar_lamaran(status="dilamar", cari="pt c", jumlah=5)
        self.assertIn("token=rahasia", seen["url"])
        self.assertIn("status=dilamar", seen["url"])
        self.assertIn("q=pt+c", seen["url"])
        self.assertIn('"ML"', out)

    def test_missing_token_explains(self):
        self.assertIn("STATUS_TOKEN", lamaran.Tools().daftar_lamaran())


STATUS = {
    "updated": "2026-12-02T10:00:00+07:00", "level": "warn",
    "vps": {"cpu": 69, "ram": 82, "disk": 46, "down": ["cv-bot"], "backup_ok": True, "backup_at": "03:30",
            "load": 0.69, "uptime_days": 9, "history": {"ram": [1, 2, 3]}},
    "router": {"ag": "403", "cx": "ok"}, "quota": {"error": "x"},
    "queue": {"running": 1, "queued": 0, "failed": 2, "recent": [{"title": "Riset"}]},
    "today": {"items": [{"time": "09:00", "title": "Standup"}], "calendar": "ok"},
    "jobs": {"new_matches": 3, "followup_due": 1, "top_new": [{"title": "ML", "company": "PT C"}]},
    "github": {"today": 2, "streak": 23, "total": 5202, "weeks": [[1, 2]], "user": "Fqih"},
}


class KondisiToolTest(unittest.TestCase):
    def run_tool(self, method):
        tool = kondisi.Tools()
        tool.valves.STATUS_TOKEN = "rahasia"
        seen = {}

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps(STATUS).encode()

        def fake_urlopen(url, timeout):
            seen["url"] = url
            return Resp()

        with mock.patch("urllib.request.urlopen", fake_urlopen):
            out = json.loads(getattr(tool, method)())
        self.assertIn("token=rahasia", seen["url"])
        return out

    def test_server_status_drops_history(self):
        out = self.run_tool("kondisi_server")
        self.assertEqual(out["vps"]["down"], ["cv-bot"])
        self.assertNotIn("history", out["vps"])
        self.assertEqual(out["router"], {"ag": "403", "cx": "ok"})
        self.assertEqual(out["antrean_tugas"]["failed"], 2)

    def test_daily_summary_has_agenda_jobs_github(self):
        out = self.run_tool("ringkasan_hari_ini")
        self.assertEqual(out["agenda"][0]["title"], "Standup")
        self.assertEqual(out["lamaran"]["followup_due"], 1)
        self.assertEqual(out["github"], {"today": 2, "streak": 23})

    def test_missing_token_explains(self):
        self.assertIn("STATUS_TOKEN", kondisi.Tools().kondisi_server())


if __name__ == "__main__":
    unittest.main()
