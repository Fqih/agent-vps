"""Arka gateway: an OpenAI-compatible /v1 on the hub that adds the owner's persona, so every
channel (VS Code, WhatsApp, Discord, email) talks to one assistant. Clients authenticate with
their own 9Router key, which is passed through; the hub adds no auth of its own.

Model "arka" walks ARKA_MODELS until one answers; "arka/<id>" pins one 9Router model.
The persona lives on the VPS (ARKA_PERSONA), not in this public repo.
"""
from __future__ import annotations

import os
from pathlib import Path

from modelhub.guard import find_secrets

PERSONA = Path(os.environ.get("ARKA_PERSONA") or Path.home() / ".config/arka/persona.md")
CHAIN = [m for m in os.environ.get("ARKA_MODELS", "cc/claude-sonnet-5-5,cx/gpt-6.2-sol,ag/gemini-3.8-flash-tiered").split(",") if m]
SAFE = tuple(p + "/" for p in os.environ.get("MODELHUB_SENSITIVE", "cc,cx").split(",") if p)
FALLBACK_PERSONA = "Kamu adalah Arka, asisten AI pribadi Faqih. Jawab ringkas dan teknis."
PASSTHROUGH = ("stream", "stream_options", "temperature", "top_p", "max_tokens", "stop", "tools", "tool_choice",
               "response_format", "reasoning_effort")
ROLES = {"system", "user", "assistant", "tool"}


def persona() -> str:
    try:
        return PERSONA.read_text().strip() or FALLBACK_PERSONA
    except OSError:
        return FALLBACK_PERSONA


def model_list(models: list, favorites: list) -> list:
    chat = {m["id"] for m in models if m["chat"]}
    pinned = [m for m in dict.fromkeys(favorites + CHAIN) if m in chat]
    return [{"id": i, "object": "model", "owned_by": "arka"} for i in ["arka"] + [f"arka/{m}" for m in pinned]]


def targets(model, models: list) -> list:
    chat = {m["id"] for m in models if m["chat"]}
    if model == "arka":
        found = [m for m in CHAIN if m in chat]
    elif isinstance(model, str) and model.startswith("arka/") and model[5:] in chat:
        found = [model[5:]]
    else:
        raise ValueError("model harus 'arka' atau 'arka/<model 9Router>'")
    if not found:
        raise ValueError("tidak ada model ARKA_MODELS yang tersedia di 9Router")
    return found


def _text(content) -> str:
    if isinstance(content, list):  # OpenAI multi-part content
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content if isinstance(content, str) else ""


def safe_targets(found: list, messages: list) -> list:
    """Drop models outside the sensitive allowlist when the prompt carries secrets."""
    if not find_secrets("\n".join(_text(m.get("content")) for m in messages)):
        return found
    return [m for m in found if m.startswith(SAFE)]


def prepare(body: dict, model: str) -> dict:
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages or not all(
            isinstance(m, dict) and m.get("role") in ROLES for m in messages):
        raise ValueError("messages kosong atau formatnya salah")
    system = [persona()] + [_text(m.get("content")) for m in messages if m["role"] == "system"]
    rest = [m for m in messages if m["role"] != "system"]
    out = {k: body[k] for k in PASSTHROUGH if k in body}
    # 9Router streams when the field is missing, so always say it
    return {**out, "stream": body.get("stream") is True, "model": model, "messages": [{"role": "system", "content": "\n\n".join(system)}] + rest}
