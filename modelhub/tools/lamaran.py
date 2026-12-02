"""
title: Tracker lamaran
description: Membaca tracker lamaran kerja Faqih (bot Telegram /lamaran) lewat hub-status.
"""
import json
import urllib.parse
import urllib.request

from pydantic import BaseModel, Field


class Tools:
    class Valves(BaseModel):
        STATUS_URL: str = Field(default="http://127.0.0.1:8090/jobs")
        STATUS_TOKEN: str = Field(default="", description="STATUS_TOKEN dari ~/.hermes/hermes.env")

    def __init__(self):
        self.valves = self.Valves()

    def daftar_lamaran(self, status: str = "", cari: str = "", jumlah: int = 20) -> str:
        """
        Daftar lowongan dan lamaran dari tracker Faqih, terbaru dulu. Status yang ada: baru (lowongan cocok dari
        digest harian), disimpan, dilamar, interview, ditolak, diterima. Field next_remind adalah jadwal follow-up.
        :param status: Filter status, boleh beberapa dipisah koma, contoh "dilamar,interview". Kosong = semua.
        :param cari: Kata kunci untuk judul, perusahaan, atau lokasi. Kosong = tanpa filter.
        :param jumlah: Jumlah baris maksimal (1-200).
        """
        if not self.valves.STATUS_TOKEN:
            return "Tool belum dikonfigurasi: isi valve STATUS_TOKEN."
        query = urllib.parse.urlencode({"token": self.valves.STATUS_TOKEN, "status": status, "q": cari,
                                        "limit": jumlah})
        try:
            with urllib.request.urlopen(f"{self.valves.STATUS_URL}?{query}", timeout=15) as resp:
                rows = json.loads(resp.read())
        except Exception as e:  # reported to the model instead of breaking the chat
            return f"Tracker tidak bisa dibaca: {e}"
        return json.dumps(rows, ensure_ascii=False) if rows else "Tidak ada lamaran yang cocok."
