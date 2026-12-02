"""
title: Kondisi
description: Kondisi VPS, provider 9Router, antrean tugas, agenda hari ini, lamaran, dan GitHub dari hub-status.
"""
import json
import urllib.parse
import urllib.request

from pydantic import BaseModel, Field


class Tools:
    class Valves(BaseModel):
        STATUS_URL: str = Field(default="http://127.0.0.1:8090/status")
        STATUS_TOKEN: str = Field(default="", description="STATUS_TOKEN dari ~/.hermes/hermes.env")

    def __init__(self):
        self.valves = self.Valves()

    def _status(self):
        if not self.valves.STATUS_TOKEN:
            return None, "Tool belum dikonfigurasi: isi valve STATUS_TOKEN."
        url = f"{self.valves.STATUS_URL}?{urllib.parse.urlencode({'token': self.valves.STATUS_TOKEN})}"
        try:
            with urllib.request.urlopen(url, timeout=20) as resp:
                return json.loads(resp.read()), None
        except Exception as e:  # reported to the model instead of breaking the chat
            return None, f"hub-status tidak bisa dibaca: {e}"

    def kondisi_server(self) -> str:
        """
        Kondisi server Faqih sekarang: VPS agent-vps (CPU, RAM, disk dalam persen, container yang mati, backup,
        uptime), status tiap provider 9Router (ag=Antigravity, cx=Codex, cc=Claude Code, gh=Copilot, dll), dan antrean
        tugas hub-worker. Pakai untuk pertanyaan seperti "server aman?", "provider mana yang down?", "RAM penuh?".
        """
        data, error = self._status()
        if error:
            return error
        vps = {k: v for k, v in (data.get("vps") or {}).items() if k != "history"}
        queue = {k: v for k, v in (data.get("queue") or {}).items() if k != "recent"}
        return json.dumps({"diperbarui": data.get("updated"), "level": data.get("level"), "vps": vps,
                           "router": data.get("router"), "kuota": data.get("quota"), "antrean_tugas": queue},
                          ensure_ascii=False)

    def ringkasan_hari_ini(self) -> str:
        """
        Ringkasan hari ini untuk Faqih: agenda/kalender, lowongan baru dan lamaran yang perlu di-follow up, kontribusi
        GitHub hari ini dan streak, serta tugas latar belakang terbaru. Pakai untuk "agenda hari ini?", "ada apa hari
        ini?", atau briefing pagi.
        """
        data, error = self._status()
        if error:
            return error
        today, github = data.get("today") or {}, data.get("github") or {}
        return json.dumps({"diperbarui": data.get("updated"), "agenda": today.get("items", []),
                           "kalender": today.get("calendar"), "lamaran": data.get("jobs"),
                           "github": {"today": github.get("today"), "streak": github.get("streak")},
                           "tugas_terbaru": (data.get("queue") or {}).get("recent", [])}, ensure_ascii=False)
