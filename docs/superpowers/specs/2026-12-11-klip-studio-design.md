# Klip Studio: asisten klip podcast YouTube, siap unggah

Tanggal: 2026-12-11. Status: menunggu review. Repo: `agent-vps` (UI dan antrean) dan `Fqih/klipin` (worker dan logika klip).

## 1. Tujuan

Tempel link YouTube (misalnya podcast) di Studio. AI memilih momen terbaik, memotongnya menjadi klip vertikal 9:16 dengan subtitle dan teks hook, lalu menyiapkan caption dan hashtag. Hasilnya siap diunggah: pemilik hanya perlu review lalu approve dan download.

Kriteria berhasil:
- Satu podcast 1 jam menghasilkan minimal 10 klip yang layak tonton tanpa edit manual (exit criteria M1 klipin).
- Dari tempel link sampai klip siap review tanpa langkah manual di terminal.
- Review, edit teks, dan approve bisa dilakukan dari HP lewat tailnet.

Di luar scope versi 1 (tetap mengikuti roadmap klipin): upload otomatis ke TikTok (M5), face tracking dan layout split speaker (M4), timeline editor penuh (M3), musik dan B-roll.

## 2. Batasan dan keputusan yang sudah ada

- **Tidak ada auto-publish** (ADR-005 klipin). Klip wajib berstatus `approved` oleh pemilik. "Siap unggah" berarti mp4 dan caption sudah final, bukan terunggah otomatis.
- **ClipSpec adalah satu-satunya representasi klip** (ADR-002). Editor, AI, dan renderer tidak punya jalur edit di luar ClipSpec.
- **Timing dari Whisper, bukan dari LLM** (ADR-003).
- VPS: 1 CPU, 2 GB RAM, ffmpeg 4.2, Python 3.8, tanpa Whisper dan yt-dlp. Pekerjaan berat tidak berjalan di VPS.
- Studio (`modelhub`) memakai stdlib `http.server`, bind `127.0.0.1:8095`, diakses lewat Tailscale, dengan guard Host. Tidak menambah dependensi pihak ketiga.
- `LLM_MODEL` default klipin (`ag/gemini-3.8-flash`, ADR-011) diganti ke model Gemini 4. Pilihan final lewat eval `select_clips` M1 (hydrogen, carbon, neon pada podcast yang sama). Argon tidak dipakai karena 403 di akun ini.
- Mengunduh video YouTube lewat yt-dlp melanggar ToS YouTube, dan memposting ulang konten orang lain berisiko klaim hak cipta. Setiap job wajib mengisi `rights_note` (sumber dan izin). Ini risiko yang ditanggung pemilik.

## 3. Arsitektur

```
 Browser (HP/laptop, tailnet)
        │  /klip
        ▼
 ┌──────────────────────────── VPS ────────────────────────────┐
 │ modelhub (klip.py + klip.html/js)                            │
 │   SQLite klip.sqlite  ·  media di state/klip/<job>/<klip>/   │
 │   API browser  ·  API worker (bearer token)                  │
 └───────────────────────────▲─────────────────────────────────┘
                             │ poll / upload (Tailscale)
 ┌───────────────────────────┴──── Laptop (AMD GPU) ───────────┐
 │ worker klipin: fetch → transcribe → analyze → subtitles →    │
 │ render. Sumber video tetap di laptop.                        │
 │ LLM lewat 9Router (VPS) dengan LLM_MODEL                     │
 └──────────────────────────────────────────────────────────────┘
```

Pembagian tanggung jawab:
- **Repo klipin:** ClipSpec, LLM client, prompt, snapping, generator ASS, render, modul unduh, dan loop worker.
- **Studio (modelhub):** tabel job, penyimpanan hasil, API, halaman `/klip`. Tanpa pekerjaan piksel. VPS hanya menyimpan metadata dan hasil, seperti studio gambar yang sudah ada.
- Redis, Postgres, dan FastAPI klipin tidak dipakai di VPS. Antrean Studio cukup SQLite.

## 4. Pipeline worker

Per job, berurutan:

1. **Fetch** (`workers/fetch`, baru). `yt-dlp` mengambil video dan audio terbaik sampai 1080p dan metadata (judul, kanal, durasi, URL). Argumen tetap, tanpa shell. Video privat, dibatasi umur, atau live ditolak dengan pesan jelas. Metadata masuk `rights_note`.
2. **Transcribe** (`workers/transcribe`, sudah ada sebagian). Audio 16 kHz mono ke whisper.cpp (HIP) atau faster-whisper CPU. Keluaran: kata dengan timestamp dan diarization. Cache berdasarkan hash file.
3. **Analyze** (`workers/analyze`, sudah ada). Satu call Gemini per sumber dengan `select_clips/v1`: judul, hook, caption, hashtag, kata kunci penekanan. Hasil divalidasi dan di-snap ke batas kata, lalu menjadi ClipSpec. Sumber lebih dari ~3 jam dipotong per ~45 menit dengan overlap (ADR-007).
4. **Subtitles** (`packages/subtitles`, baru). Kata dikelompokkan 1 sampai 4 per baris (maks sekitar 18 karakter), break di tanda baca atau jeda di atas 300 ms. Preset `karaoke_bold` (kata aktif berwarna) dan `pop_word` (efek membesar). `emphasis_terms` mendapat warna atau ukuran khusus. Keluaran file ASS.
5. **Render** (`workers/render`, baru). FFmpeg: potong segmen, crop tengah ke 1080x1920 atau `fit_blur`, tempel hook di 3 detik pertama, bakar subtitle ASS, `loudnorm` −14 LUFS, H.264 dan AAC. Pratinjau 540x960 dengan preset cepat, final 1080x1920.
6. **Upload hasil** ke Studio: mp4, `clip.json` (ClipSpec), `subtitles.ass`, `caption.txt`, thumbnail.

Kegagalan:
- 9Router 429, 5xx, atau timeout: backoff eksponensial ke model yang sama, maksimal 5 percobaan, menghormati cooldown per model.
- JSON tidak valid: dua retry dengan umpan balik error, lalu `failed`.
- Job `failed` menyimpan `error_code` dan bisa di-retry dari UI.

## 5. API Studio

Semua rute di `modelhub/klip.py`, didaftarkan di `server.py`.

**Browser** (guard Host yang sudah ada):
- `POST /api/klip/jobs` dengan `{url, count, min_s, max_s, preset, rights_note}`. Server menolak URL yang bukan `youtube.com` atau `youtu.be`, dan menolak `rights_note` kosong.
- `GET /api/klip/jobs` dan `GET /api/klip/jobs/<id>`: status, progres, klip.
- `POST /api/klip/clips/<id>/review` dengan `action` salah satu dari `approve`, `reject`, `regenerate`, `edit`. `edit` membawa teks subtitle, hook, dan caption, lalu membuat tugas `render`.
- `GET /media/klip/<klip>.mp4` dengan dukungan header `Range` (206) agar pemutar HP bisa seek, dan `?download=1` untuk unduhan.

**Worker** (bearer `KLIP_WORKER_TOKEN` dari `modelhub.env`, hanya tailnet):
- `POST /api/klip/worker/claim`: worker polling tiap sekitar 10 detik. Klaim atomik dengan satu `UPDATE ... WHERE status='queued'`. Mengembalikan tugas `process` atau `render` (ClipSpec hasil edit). Setiap claim menjadi heartbeat.
- `POST /api/klip/worker/jobs/<id>/progress`: tahap dan persentase.
- `PUT /api/klip/worker/clips/<id>/files/<nama>`: unggah streaming ke disk dalam potongan, batas ukuran 300 MB per file.
- `POST /api/klip/worker/jobs/<id>/fail`: `error_code` dan pesan.

## 6. Data

Tabel `jobs`: `id`, `url`, `params` (JSON), `rights_note`, `status`, `stage`, `progress`, `error_code`, `error_msg`, `created_at`, `updated_at`.
Tabel `clips`: `id`, `job_id`, `status`, `clipspec` (JSON), `title`, `caption`, `hashtags` (JSON), `preview_path`, `final_path`, `version`, `reviewed_at`.
Tabel `tasks`: `id`, `kind` (`process` atau `render`), `target_id`, `status`, `claimed_at`, `attempt`.
Tabel `worker`: satu baris dengan `last_seen`.

Status job: `queued → fetching → transcribing → analyzing → rendering → ready_for_review`. Status klip: `ready_for_review → approved | rejected | editing → rendering → ready_for_review`. `failed` dari tahap mana pun.

## 7. Halaman `/klip`

Mobile-first. Form tempel link (jumlah klip, rentang durasi, preset, `rights_note`). Daftar job dengan progres. Kartu klip: pemutar 9:16, bidang hook dan caption yang bisa diedit, baris subtitle yang bisa diedit, tombol approve, reject, regenerate, download mp4, dan salin caption. Banner "worker offline" bila heartbeat lebih dari 60 detik. Navigasi Studio mendapat tautan ke `/klip`.

## 8. Kebersihan dan keamanan

- Worker memvalidasi ulang URL dan menjalankan `yt-dlp` tanpa shell.
- Klip `rejected` dan job lebih dari 14 hari dihapus otomatis. Batas total media dan peringatan di UI bila disk bebas di bawah 5 GB.
- Token worker tidak di-commit. Endpoint worker menolak permintaan tanpa bearer yang cocok, dengan perbandingan waktu-konstan.
- Tidak ada rute yang menerima path dari klien untuk berkas: id divalidasi dengan pola ketat sebelum dipakai membentuk path.

## 9. Pengujian

- Unit test stdlib (gaya `test_hub_llm.py`): validasi URL, `rights_note` wajib, klaim atomik tanpa dobel, handler Range (awal, tengah, di luar batas), batas unggahan, penolakan id berbahaya.
- Tes snapshot generator ASS dan builder filtergraph dari fixture ClipSpec klipin (`podcast_clip.valid.json`).
- Satu tes end-to-end dengan klip pendek di `tests/fixtures/media/`: mp4 keluaran punya 1080x1920, durasi dalam toleransi, dan jalur subtitle terbakar.
- Tes UI manual di HP lewat tailnet sebelum dinyatakan selesai.

## 10. Urutan pengerjaan yang diusulkan

1. Worker headless di laptop: `klipin clip <url>` menghasilkan folder klip (fetch, transcribe, analyze, subtitles, render). Ini M1 klipin dan membuktikan kualitas.
2. Antrean dan API Studio di VPS, worker polling.
3. Halaman `/klip`: daftar, pemutar, approve atau reject.
4. Edit teks dan render ulang.
5. Eval model (`LLM_MODEL`) dan pembersihan otomatis.

## 11. Pertanyaan terbuka

- Gaya subtitle final dan font (butuh font Indonesia yang aman lisensi).
- Berapa klip per podcast dan rentang durasi default (usulan: 8 sampai 12 klip, 30 sampai 60 detik).
- Apakah label "dibuat dengan AI" aktif secara default.
