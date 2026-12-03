"""
title: Arka Otomatis
description: Picks a 9Router model per message (code, image, quick, general, secrets) and falls back when one fails.
"""
import json
import re

import aiohttp
from pydantic import BaseModel, Field

# Each route is a fallback chain. Secrets only go to the first-party subscriptions (Claude Code, Codex).
ROUTES = {
    "rahasia": "cc/claude-sonnet-5-5;cx/gpt-6.2-sol",
    "gambar": "cx/gpt-6.2-sol;cc/claude-sonnet-5-5;ag/gemini-3.8-flash-tiered",
    "kode": "cc/claude-sonnet-5-5;cx/gpt-6.2-sol;ds/deepseek-v4-pro",
    "cepat": "ds/deepseek-v4-flash;ag/gemini-3.8-flash-tiered;gh/gpt-4o-mini",
    "umum": "cc/claude-sonnet-5-5;cx/gpt-6.2-sol;ds/deepseek-v4-pro",
}
NAMES = {
    "cc/claude-sonnet-5-5": "Claude Sonnet 5.5",
    "cx/gpt-6.2-sol": "GPT 6.2 Sol",
    "ag/gemini-3.8-flash-tiered": "Gemini 3.8 Flash",
    "ds/deepseek-v4-pro": "DeepSeek V4 Pro",
    "ds/deepseek-v4-flash": "DeepSeek V4 Flash",
    "gh/gpt-4o-mini": "GPT 4o Mini",
}
SECRET = re.compile(
    r"(api[_-]?key|token|password|passwd|secret|kata ?sandi)\s*[:=]\s*\S{8,}"
    r"|sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|-----BEGIN [A-Z ]*PRIVATE KEY",
    re.IGNORECASE,
)
CODE = re.compile(
    r"```|traceback|exception|stack ?trace|\berror\b|\bbug\b|\bdebug|\bkode\b|\bcode\b|\bscript\b|\bfungsi\b"
    r"|\bfunction\b|\bdef \w+\(|\bimport \w|\bclass \w+|\bsql\b|\bquery\b|\bregex\b|\bdocker|\bgit\b|\bapi\b"
    r"|\b(python|javascript|typescript|react|node|bash|yaml|json|html|css)\b",
    re.IGNORECASE,
)
QUICK_CHARS = 160


def text_of(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return " ".join(p.get("text", "") for p in content if p.get("type") == "text")
    return content or ""


def has_image(message: dict) -> bool:
    content = message.get("content")
    return isinstance(content, list) and any(p.get("type") == "image_url" for p in content)


def route(history: list) -> tuple:
    """(label, model chain) for the conversation; the last user message decides, secrets anywhere win."""
    users = [m for m in history if m.get("role") == "user"]
    if any(SECRET.search(text_of(m)) for m in users):
        return "rahasia", ROUTES["rahasia"]
    last = users[-1] if users else {}
    text = text_of(last)
    if has_image(last):
        return "gambar", ROUTES["gambar"]
    if CODE.search(text):
        return "kode", ROUTES["kode"]
    if len(text) <= QUICK_CHARS and len(users) <= 3:
        return "cepat", ROUTES["cepat"]
    return "umum", ROUTES["umum"]


class Pipe:
    class Valves(BaseModel):
        ROUTER_URL: str = Field(default="http://127.0.0.1:20128/v1")
        ROUTER_KEY: str = Field(default="")
        TASK_MODEL: str = Field(default="gh/gpt-4o-mini;ds/deepseek-v4-flash", description="Judul/tag chat")

    def __init__(self):
        self.valves = self.Valves()

    async def stream(self, session, model: str, messages: list):
        """Yield text chunks from a streaming 9Router chat completion."""
        async with session.post(
            f"{self.valves.ROUTER_URL}/chat/completions",
            json={"model": model, "messages": messages, "stream": True},
            headers={"Authorization": f"Bearer {self.valves.ROUTER_KEY}"},
        ) as resp:
            if resp.status != 200:
                raise RuntimeError(f"HTTP {resp.status}: {(await resp.text())[:200]}")
            async for raw in resp.content:
                line = raw.decode("utf-8", "ignore").strip()
                if not line.startswith("data:") or line == "data: [DONE]":
                    continue
                try:
                    delta = json.loads(line[5:])["choices"][0].get("delta") or {}
                except (ValueError, KeyError, IndexError):
                    continue
                if delta.get("content"):
                    yield delta["content"]

    async def speak(self, session, spec: str, messages: list, used: dict):
        """Stream from the first model in 'a;b;c' that starts answering; used['model'] records which one."""
        error = None
        for candidate in spec.split(";"):
            got_text = False
            try:
                async for chunk in self.stream(session, candidate, messages):
                    if not got_text:
                        got_text, used["model"] = True, candidate
                        if used.get("on_start"):
                            await used["on_start"](candidate)
                    yield chunk
                if got_text:
                    return
                error = RuntimeError("jawaban kosong")
            except Exception as e:
                if got_text:
                    raise
                error = e
        raise RuntimeError(f"semua model gagal: {error}")

    async def pipe(self, body: dict, __task__=None, __event_emitter__=None):
        messages = body.get("messages", [])
        timeout = aiohttp.ClientTimeout(total=900, sock_read=300)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            if __task__:  # title/tags/follow-ups: cheap model
                async for chunk in self.speak(session, self.valves.TASK_MODEL, messages, {}):
                    yield chunk
                return
            label, spec = route(messages)

            async def announce(model):
                if __event_emitter__:
                    await __event_emitter__({"type": "status", "data": {
                        "description": f"{NAMES.get(model, model.split('/')[-1])} · {label}", "done": True}})

            try:
                async for chunk in self.speak(session, spec, messages, {"on_start": announce}):
                    yield chunk
            except Exception as e:
                yield f"\n\n_Arka Otomatis gagal: {e}_"
