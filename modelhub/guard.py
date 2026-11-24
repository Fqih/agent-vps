"""
title: Sensitive data guard
description: Blocks prompts that look like secrets or personal data unless the model is on the sensitive allowlist.
"""
# This file is self-contained on purpose: the hub imports find_secrets(), and owui.install_guard() uploads
# the whole file to Open WebUI as a global filter function, so both apps enforce the same rule.
import re

# Model id prefixes allowed to receive sensitive data. owui.install_guard() rewrites this line.
SENSITIVE_PREFIXES = ("cc/", "cx/")

PATTERNS = [
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("API key/token", re.compile(r"\b(sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{30,}|"
                                 r"AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|xox[abpr]-[A-Za-z0-9-]{10,}|"
                                 r"aa_[A-Za-z0-9]{24,}|\d{8,10}:AA[A-Za-z0-9_-]{30,})")),
    ("password", re.compile(r"(?i)\b(password|passwd|kata sandi|sandi)\s*[:=]\s*\S{4,}")),
    ("NIK", re.compile(r"(?<!\d)[1-9]\d{5}[0-7]\d[01]\d{7}(?!\d)")),
]
CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def find_secrets(text: str) -> list:
    """Labels of the secret kinds found in text, in a stable order."""
    found = [label for label, pattern in PATTERNS if pattern.search(text)]
    if any(_luhn(re.sub(r"\D", "", m.group())) for m in CARD.finditer(text)):
        found.append("nomor kartu")
    return found


def is_sensitive_model(model_id: str) -> bool:
    return str(model_id or "").startswith(SENSITIVE_PREFIXES)


def _text(messages) -> str:
    parts = []
    for msg in messages or []:
        content = msg.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            parts.extend(p.get("text", "") for p in content if isinstance(p, dict))
    return "\n".join(parts)


class Filter:
    def inlet(self, body: dict) -> dict:
        if is_sensitive_model(body.get("model")):
            return body
        found = find_secrets(_text(body.get("messages")))
        if found:
            raise Exception(
                f"Prompt berisi {', '.join(found)}. Model ini tidak ada di daftar aman untuk data sensitif. "
                f"Hapus datanya atau pakai model berawalan {', '.join(SENSITIVE_PREFIXES)}.")
        return body
