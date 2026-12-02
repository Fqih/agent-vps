import unittest
from unittest import mock

from modelhub import owui


class PrettyNameTest(unittest.TestCase):
    def test_provider_becomes_label_without_slash(self):
        self.assertEqual(owui.pretty_name("cx/gpt-6.2-sol"), "GPT 6.2 Sol (Codex)")
        self.assertEqual(owui.pretty_name("cc/claude-opus-5-5"), "Claude Opus 5.5 (Claude Code)")
        self.assertEqual(owui.pretty_name("ag/gemini-3.8-flash-high"), "Gemini 3.8 Flash High (Antigravity)")
        self.assertEqual(owui.pretty_name("ds/deepseek-v4.1-flash"), "DeepSeek V4.1 Flash (DeepSeek)")

    def test_nested_ids_suffixes_and_unknown_providers(self):
        self.assertEqual(owui.pretty_name("openrouter/moonshotai/kimi-k3"), "Kimi K3 (OpenRouter)")
        self.assertEqual(owui.pretty_name("cx/gpt-6.2-sol[1m]"), "GPT 6.2 Sol 1M (Codex)")
        self.assertEqual(owui.pretty_name("oc/deepseek-v4.1-flash-free"), "DeepSeek V4.1 Flash Free (OpenCode)")
        self.assertEqual(owui.pretty_name("zz/qwen3-coder:free"), "Qwen3 Coder Free (zz)")
        self.assertEqual(owui.pretty_name("claude-opus-5-5"), "Claude Opus 5.5")
        self.assertEqual(owui.pretty_name("claude-haiku-4-5-20251001"), "Claude Haiku 4.5 20251001")
        self.assertEqual(owui.pretty_name("gh/gpt-4o-mini-2024-07-18"), "GPT 4o Mini 2024-07-18 (Copilot)")
        self.assertEqual(owui.pretty_name("gh/gpt-4.1-2025-04-14"), "GPT 4.1 2025-04-14 (Copilot)")
        for model_id in ("cx/gpt-6.2-sol", "openrouter/openai/gpt-5.6-luna", "nvidia/meta/llama-guard-4-12b"):
            self.assertNotIn("/", owui.pretty_name(model_id))


class SyncNamesTest(unittest.TestCase):
    def test_creates_missing_rows_and_renames_only_auto_names(self):
        calls = []
        rows = [
            {"id": "cx/a-1", "name": "cx/a-1", "meta": {"x": 1}, "params": {}, "is_active": False},
            {"id": "cc/b", "name": "Nama manual", "meta": {}, "params": {}, "is_active": True},
            {"id": "ds/c", "name": "C (DeepSeek)", "meta": {"auto_name": True}, "params": {}, "is_active": True},
            {"id": "ds/d", "name": "Old Format (DeepSeek)", "meta": {"auto_name": True}, "params": {}, "is_active": True},
        ]
        models = [{"id": i, "owned_by": "openai"} for i in ("cx/a-1", "cc/b", "ds/c", "gh/new-one", "flash-code")]
        models.append({"id": "arka-karier", "owned_by": "openai", "info": {"base_model_id": "cc/x"}})
        models.append({"id": "arka_konsultan", "owned_by": "arena", "pipe": {"type": "pipe"}})

        def api(key, method, path, body=None):
            calls.append((method, path, body))
            return {"/api/v1/models/base": rows, "/api/models": {"data": models}}.get(path)

        with mock.patch.object(owui, "api", api):
            changed = owui.sync_names("k")

        self.assertEqual(changed, 4)
        imported = [b for m, p, b in calls if p == "/api/v1/models/import"]
        self.assertEqual(imported, [{"models": [
            {"id": "flash-code", "name": "Flash Code", "meta": {"auto_name": True}, "params": {}, "is_active": True},
            {"id": "gh/new-one", "name": "New One (Copilot)", "meta": {"auto_name": True}, "params": {}, "is_active": True}]}])
        updates = [b for m, p, b in calls if p == "/api/v1/models/model/update"]
        self.assertEqual(updates, [  # keeps is_active and meta, marks the name as automatic
            dict(rows[0], name="A 1 (Codex)", meta={"x": 1, "auto_name": True}),
            dict(rows[3], name="D (DeepSeek)", meta={"auto_name": True})])


if __name__ == "__main__":
    unittest.main()
