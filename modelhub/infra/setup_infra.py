"""Install 'Arka Infra' (owner only): answers about Faqih's laptops, VPS, domains and tooling from the KB notes.

Run on agent-vps: python3 setup_infra.py kb.md   (kb.md = the notes concatenated; see sync_kb.sh on the laptop)
The notes go straight into the system prompt (about 15k tokens): no embeddings, so no extra RAM in Open WebUI.
"""
import json
import os
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:3010"
MODEL_ID = "arka-infra"
KEY = next(l.split("=", 1)[1].strip() for l in open(os.path.expanduser("~/.config/modelhub.env"))
           if l.startswith("OWUI_API_KEY="))

SYSTEM = """Kamu adalah Arka Infra, asisten teknis untuk perangkat dan server pribadi Faqih: laptop, VPS agent-vps, domain, dan tooling AI.

Sumber fakta adalah catatan knowledge base (KB) di bawah, yang ditulis dari sesi kerja sebelumnya. Aturan:
- Jawab berdasarkan KB. Sebut nama catatan sumbernya, misalnya (Server agent-vps).
- Kalau KB tidak memuat jawabannya, bilang terus terang, lalu sarankan perintah untuk mengeceknya (misalnya lewat ssh agent-vps).
- KB tidak menyimpan rahasia, hanya lokasi file. Jangan menebak isi token atau password.
- Catatan bertanggal: kalau ada beberapa versi fakta, yang tanggalnya paling baru yang berlaku.
- Beri perintah yang bisa langsung dijalankan. Ringkas dan teknis.

===== KB NOTES =====
"""


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]


MODEL = {
    "id": MODEL_ID,
    "base_model_id": "cc/claude-sonnet-5-5",
    "name": "Arka Infra",
    "meta": {
        "profile_image_url": "/static/favicon.png",
        "description": "Tanya soal laptop, VPS, domain, layanan, dan tooling Faqih (dari KB)",
        "toolIds": ["baca_url", "kondisi"],
        "capabilities": {"vision": True, "file_upload": True, "web_search": True, "citations": True},
        "suggestion_prompts": [
            {"title": ["Layanan di VPS", "port, container, timer"], "content": "Layanan apa saja yang jalan di agent-vps dan di port berapa?"},
            {"title": ["Masalah terbuka", "Known Issues"], "content": "Apa saja masalah yang masih terbuka di setup saya, urut prioritas?"},
            {"title": ["Cara backup & restore", "langkah lengkap"], "content": "Bagaimana sistem backup VPS saya bekerja dan cara restore-nya?"},
            {"title": ["Spek laptop", "ThinkPad / ASUS"], "content": "Ringkas spek dan setup laptop saya."},
        ],
    },
    "params": {"system": SYSTEM + open(sys.argv[1]).read(), "temperature": 0.3, "function_calling": "native"},
    "is_active": True,
}

status, _ = call("GET", f"/api/v1/models/model?id={MODEL_ID}")
path = "/api/v1/models/model/update" if status == 200 else "/api/v1/models/create"
status, res = call("POST", path, MODEL)
print("model", path, status, "ok" if status == 200 else res)
sys.exit(0 if status == 200 else 1)
