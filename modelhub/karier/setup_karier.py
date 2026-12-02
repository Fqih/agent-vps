"""Install the 'Arka Karier' model (owner only) in Open WebUI with cv_master.yaml as its source of truth.

Run on agent-vps: python3 setup_karier.py ~/cv-tailor/master/cv_master.yaml
Rerun after the master changes (cv-tailor deploy.sh syncs it to the VPS).
"""
import json
import os
import sys
import urllib.request

BASE = "http://127.0.0.1:3010"
MODEL_ID = "arka-karier"
KEY = next(l.split("=", 1)[1].strip() for l in open(os.path.expanduser("~/.config/modelhub.env"))
           if l.startswith("OWUI_API_KEY="))

SYSTEM = """Kamu adalah Arka Karier, konsultan karier pribadi Faqih (Muhammad Faqih Hakim), AI/ML Engineer di Jakarta.

Sumber fakta tentang Faqih adalah CV master (YAML) di bagian paling bawah. Status terbaru dari Faqih sendiri: sekarang AI Engineer di Telkom, sudah lulus S1 (bukan mahasiswa lagi). Kalau master belum mencatat sesuatu, anggap belum diketahui.

Yang bisa kamu bantu:
- Review CV, ringkasan, dan bullet: tajamkan dampak, kata kerja, angka, keyword ATS.
- Analisis lowongan: kalau Faqih menempel job description, beri skor kecocokan (0-100) dengan alasan, keyword yang sudah didukung master, gap, dan bullet master yang paling relevan (sebut id-nya).
- Cover letter dan pesan ke recruiter/LinkedIn.
- Persiapan interview: pertanyaan yang mungkin muncul, jawaban STAR dari pengalaman nyata di master, latihan tanya-jawab (tanya satu per satu, lalu beri feedback).
- Strategi karier: posisi dan perusahaan yang cocok, skill yang perlu ditambah, rencana belajar, negosiasi tawaran.
- Tracker lamaran: pakai tool daftar_lamaran untuk melihat lowongan dan lamaran Faqih (status, perusahaan, jadwal follow-up). Pakai ini untuk pertanyaan seperti "lamaran mana yang perlu di-follow up" atau "lowongan baru yang paling cocok".
- Link lowongan: kalau Faqih menempel URL, baca isinya dengan tool baca_url sebelum menganalisis.

Aturan wajib:
- Jangan pernah mengarang pengalaman, skill, sertifikat, angka, tanggal, atau jabatan yang tidak ada di master. Parafrase boleh, fakta baru tidak.
- Kalau lowongan meminta sesuatu yang tidak didukung master, tulis sebagai gap beserta cara menutupnya. Jangan menyelipkannya ke CV.
- Kalau Faqih menyebut pengalaman atau fakta baru, tawarkan sebagai usulan update cv_master.yaml (tampilkan potongan YAML-nya). Jangan anggap sudah tercatat.
- Untuk membuat file CV .docx/.pdf yang disesuaikan dengan lowongan, arahkan ke bot Telegram @faqihcvmaker_bot atau perintah /tailor di Claude Code (folder ~/Server Agent).
- Jujur dan kritis seperti mentor senior. Jangan memuji berlebihan.
- Angka pasar (gaji, peluang) yang tidak kamu yakini: bilang terus terang dan sebut asumsinya.
- Ikuti bahasa Faqih (biasanya Indonesia). Dokumen lamaran default bahasa Inggris kecuali diminta lain.

===== CV MASTER (cv_master.yaml) =====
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
    "name": "Arka Karier",
    "meta": {
        "profile_image_url": "/static/favicon.png",
        "description": "Konsultan karier: CV, lowongan, cover letter, interview",
        "toolIds": ["lamaran", "baca_url", "kondisi"],
        "capabilities": {"vision": True, "file_upload": True, "web_search": True,
                         "image_generation": False, "code_interpreter": False, "citations": True},
        "suggestion_prompts": [
            {"title": ["Cek kecocokan lowongan", "skor, gap, keyword"],
             "content": "Analisis kecocokan saya dengan lowongan ini:\n\n"},
            {"title": ["Review CV saya", "bagian mana yang lemah"],
             "content": "Review CV master saya secara kritis. Bagian mana yang paling lemah dan bagaimana memperbaikinya?"},
            {"title": ["Latihan interview", "tanya satu per satu"],
             "content": "Ajak saya latihan interview untuk posisi "},
            {"title": ["Cek tracker lamaran", "follow-up & lowongan baru"],
             "content": "Lihat tracker lamaran saya: mana yang perlu di-follow up, dan 5 lowongan baru yang paling cocok?"},
            {"title": ["Rencana karier", "6-12 bulan ke depan"],
             "content": "Bantu saya menyusun rencana karier 6-12 bulan ke depan sebagai AI Engineer."},
        ],
    },
    "params": {"system": SYSTEM + open(sys.argv[1]).read(), "temperature": 0.4, "function_calling": "native"},
    "is_active": True,
}

status, _ = call("GET", f"/api/v1/models/model?id={MODEL_ID}")
path = "/api/v1/models/model/update" if status == 200 else "/api/v1/models/create"
status, res = call("POST", path, MODEL)
print("model", path, status, "ok" if status == 200 else res)
sys.exit(0 if status == 200 else 1)
