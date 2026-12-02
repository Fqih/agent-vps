"""Install Arka's prompt library (type / in the chat box). Owner only. Run on agent-vps; safe to rerun."""
import json
import os
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:3010"
KEY = next(l.split("=", 1)[1].strip() for l in open(os.path.expanduser("~/.config/modelhub.env"))
           if l.startswith("OWUI_API_KEY="))

# command, name, content. Never use "dokumen" or "desain": Arka Konsultan reads those as its own commands.
PROMPTS = [
    ("review-kode", "Review kode", "Review kode berikut. Urutkan temuan dari yang paling parah: bug, masalah keamanan, "
     "edge case, lalu bagian yang bisa disederhanakan. Untuk tiap temuan sebut baris/bagiannya dan beri perbaikan "
     "konkret. Jangan memuji.\n\n```\n\n```"),
    ("pesan-commit", "Pesan commit", "Buat pesan commit dari diff ini. Format conventional commit (feat/fix/refactor/"
     "docs/test/chore/perf/ci), subjek imperatif huruf kecil maksimal 72 karakter tanpa titik, body menjelaskan "
     "alasan (bukan apa), dibungkus 72 kolom. Tanpa emoji, tanpa Co-Authored-By.\n\n```diff\n\n```"),
    ("jelaskan-error", "Jelaskan error", "Jelaskan error ini: penyebab paling mungkin, cara memastikan (perintah "
     "cek), lalu perbaikan. Kalau ada beberapa kemungkinan, urutkan dari yang paling mungkin.\n\n```\n\n```"),
    ("ringkas-paper", "Ringkas paper", "Ringkas paper/artikel yang saya lampirkan: masalah, metode, dataset, hasil "
     "utama (dengan angka), keterbatasan, dan relevansinya untuk pekerjaan AI engineer. Tutup dengan 3 hal yang "
     "bisa saya coba."),
    ("email-formal", "Email formal", "Tulis email formal dan singkat dalam bahasa yang sama dengan instruksi saya. "
     "Beri subjek. Nada sopan, langsung ke inti, tanpa basa-basi berlebihan. Isi email:\n\n"),
    ("terjemah-en", "Terjemah ke Inggris", "Terjemahkan ke bahasa Inggris yang natural dan profesional. Istilah "
     "teknis tetap. Keluarkan terjemahannya saja.\n\n"),
    ("terjemah-id", "Terjemah ke Indonesia", "Terjemahkan ke bahasa Indonesia yang natural. Istilah teknis tetap "
     "dalam bahasa Inggris. Keluarkan terjemahannya saja.\n\n"),
    ("rapikan-teks", "Rapikan teks", "Rapikan tulisan ini: perbaiki ejaan, tata bahasa, dan alur, tanpa mengubah "
     "makna atau menambah fakta. Pertahankan bahasa aslinya. Keluarkan versi rapinya saja.\n\n"),
    ("readme", "Buat README", "Buat README.md untuk proyek ini: apa ini (satu paragraf), fitur, cara install, cara "
     "pakai dengan contoh perintah, konfigurasi/env, struktur folder, lisensi. Gaya manusia, langsung, tanpa "
     "kata-kata pemasaran. Info proyek:\n\n"),
    ("buat-tes", "Buat unit test", "Tulis unit test untuk kode ini dengan framework yang sesuai (pytest untuk "
     "Python, vitest untuk TS/JS). Cakup jalur normal, edge case, dan error. Satu perilaku per tes, nama tes "
     "deskriptif.\n\n```\n\n```"),
    ("sql", "Bantu SQL", "Tulis query SQL untuk kebutuhan ini. Sebut asumsi skema, pakai parameter (bukan string "
     "concat), dan jelaskan index yang membantu. Dialek: PostgreSQL kecuali saya sebut lain.\n\nKebutuhan:\n"),
    ("regex", "Bantu regex", "Buat regex untuk kebutuhan ini, jelaskan tiap bagiannya, dan beri 3 contoh yang cocok "
     "dan 3 yang tidak cocok. Bahasa: Python kecuali saya sebut lain.\n\nKebutuhan:\n"),
    ("post-linkedin", "Post LinkedIn", "Tulis post LinkedIn dari poin-poin ini. Bahasa Inggris kecuali saya minta "
     "lain, 120-200 kata, pembuka yang kuat tanpa clickbait, konkret (angka, apa yang dipelajari), tanpa emoji "
     "berlebihan, maksimal 3 hashtag relevan. Jangan mengarang klaim.\n\nPoin:\n"),
    ("rencana", "Rencana kerja", "Pecah tujuan ini jadi rencana kerja: langkah berurutan, tiap langkah kecil dan "
     "bisa dicek selesai, perkiraan waktu, risiko, dan langkah pertama yang bisa dikerjakan hari ini.\n\nTujuan:\n"),
]


def call(method, path, body=None):
    req = urllib.request.Request(BASE + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()[:300]


_, existing = call("GET", "/api/v1/prompts/")
by_command = {p["command"].lstrip("/"): p["id"] for p in (existing if isinstance(existing, list) else [])}
for command, name, content in PROMPTS:
    form = {"command": command, "name": name, "content": content, "tags": ["arka"]}
    if command in by_command:
        status, res = call("POST", f"/api/v1/prompts/id/{by_command[command]}/update", form)
    else:
        status, res = call("POST", "/api/v1/prompts/create", form)
    print(f"/{command}", status, "" if status == 200 else res)
