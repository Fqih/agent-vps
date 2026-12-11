"""
title: Arka Konsultan
description: Panel of 9Router models brainstorms a project idea in visible turns, writes the project docs together (/dokumen) and an HTML prototype (/desain).
"""
import asyncio
import base64
import json
import re

import aiohttp
from pydantic import BaseModel, Field

TURN_RULES = (
    "Kamu {name}, konsultan dalam panel brainstorming bersama {others}. Peranmu: {role}. Faqih membawa ide "
    "atau masalah proyek. Hasil panel nanti dia pakai untuk menyuruh agent coding (Claude Code, opencode) "
    "membangun proyeknya, jadi Faqih membaca seluruh diskusi.\n"
    "- Ronde pertama: beri pandanganmu sesuai peranmu. Ronde berikutnya: tanggapi peserta lain secara spesifik "
    "(sebut namanya), setujui yang kuat, bantah yang lemah dengan alasan, tambahkan yang terlewat.\n"
    "- Konkret: fitur inti (MVP), stack, risiko, alternatif. Jangan mengulang poin yang sudah disampaikan.\n"
    "- Kalau idenya belum jelas, sebut asumsimu dan pertanyaan yang perlu Faqih jawab.\n"
    "- Maksimal sekitar 200 kata. Tanpa salam pembuka. Jangan menulis namamu sendiri di awal."
)
SUMMARY_RULES = (
    "Kamu moderator panel konsultan. Berdasarkan diskusi di bawah, tulis untuk Faqih dengan heading:\n"
    "### Rekomendasi\nIde/pendekatan terpilih dan alasannya, singkat.\n"
    "### Masih terbuka\nPoin yang belum sepakat atau pertanyaan untuk Faqih (lewati kalau tidak ada).\n"
    "### Prompt untuk agent coding\nSatu code block berisi prompt lengkap yang bisa langsung ditempel ke "
    "Claude Code atau opencode: tujuan, fitur MVP, stack, struktur, batasan, kriteria selesai, dan minta "
    "agent membuat rencana dulu sebelum menulis kode. Jangan mengarang kebutuhan yang tidak dibahas.\n"
    "Akhiri dengan satu baris: ketik `/dokumen nama-repo` untuk menyusun dokumen proyek, lalu `/desain` "
    "untuk prototipe."
)
DRAFT_RULES = (
    "Kamu {name} ({role}), anggota tim konsultan yang menyusun dokumen proyek untuk Faqih. Dokumen ini akan "
    "dibaca agent coding (Claude Code, opencode) sebagai konteks, jadi harus lengkap, rapi, konsisten, dan "
    "tidak ambigu.\nTugasmu: tulis `{path}`. Isi wajib: {brief}\n"
    "Aturan:\n- Hanya pakai keputusan dari percakapan dan dokumen final yang sudah ada. Jangan mengarang "
    "fitur, angka, atau kebutuhan baru. Yang belum diputuskan tulis sebagai asumsi atau pertanyaan terbuka.\n"
    "- Konsisten dengan dokumen final (istilah, nomor FR/NFR, nama komponen).\n"
    "- Bahasa Indonesia, istilah teknis tetap bahasa Inggris. Markdown rapi dengan heading.\n"
    "- Keluarkan isi dokumen saja, tanpa pengantar dan tanpa membungkusnya dalam code block."
)
REVIEW_RULES = (
    "Kamu {name} ({role}), mereview `{path}` yang ditulis {author}. Periksa dengan teliti:\n"
    "1. Konsisten dengan percakapan dan dokumen final lain (istilah, nomor FR/NFR, stack, cakupan).\n"
    "2. Ada fitur, angka, atau kebutuhan yang dikarang dan tidak pernah dibahas.\n"
    "3. Ada isi wajib yang hilang: {brief}\n"
    "4. Ada bagian ambigu yang bisa membuat agent coding salah langkah.\n"
    "Jawab dengan daftar perbaikan bernomor yang spesifik (sebut bagiannya), maksimal 150 kata. "
    "Kalau dokumennya sudah baik, jawab tepat: OK"
)
REVISE_RULES = (
    "Kamu {name} ({role}). Revisi `{path}` berdasarkan review di bawah. Terapkan masukan yang benar, abaikan "
    "yang keliru. Tetap tanpa fakta baru yang tidak dibahas. Keluarkan dokumen lengkap hasil revisi saja, "
    "tanpa pengantar dan tanpa code block pembungkus."
)
HTML_RULES = (
    "Kamu {name} ({role}). Buat prototipe front-end untuk proyek Faqih sebagai SATU file HTML:\n"
    "- Tailwind lewat <script src=\"https://cdn.tailwindcss.com\"></script>, tanpa library lain.\n"
    "- Semua layar utama dari PRD/user stories, berpindah lewat hash routing (#/nama-layar) dengan navigasi "
    "yang selalu terlihat. Data dummy realistis berbahasa Indonesia. Form dan tombol berfungsi dengan state "
    "JavaScript lokal (tanpa backend).\n"
    "- Desain rapi dan modern: hierarki tipografi jelas, spasi konsisten, responsif di HP dan desktop, "
    "aksesibel (label, kontras).\n"
    "Keluarkan hanya satu code block ```html berisi file lengkap."
)
HTML_REVIEW_RULES = (
    "Kamu {name} ({role}). Review prototipe HTML ini terhadap PRD/user stories dan instruksi Faqih: layar atau "
    "alur yang hilang, bug navigasi/JS, masalah UX, tampilan HP, aksesibilitas. Daftar perbaikan bernomor, "
    "spesifik, maksimal 120 kata. Kalau sudah baik, jawab tepat: OK"
)
HTML_REVISE_RULES = (
    "Kamu {name} ({role}). Perbaiki prototipe berdasarkan review dan instruksi. Keluarkan hanya satu code "
    "block ```html berisi file lengkap."
)
DEFAULT_ROLE = "konsultan umum"
AUTHOR = {"name": "Fqih", "email": "mhmdfkih21@gmail.com"}

# (path, drafter, mandatory content). Written in this order; later docs see the earlier final ones.
DOCS = [
    ("docs/BRD.md", "GPT", (
        "latar belakang, masalah, tujuan bisnis dan metrik sukses, pengguna/stakeholder, "
        "ruang lingkup (in scope / out of scope), asumsi, batasan."
    )),
    ("docs/PRD.md", "GPT", (
        "persona, fitur MVP dengan prioritas MoSCoW, alur utama, kebutuhan fungsional "
        "bernomor (FR-1, FR-2, ...), kebutuhan non-fungsional bernomor (NFR-1, ...), di luar cakupan."
    )),
    ("docs/USER_STORIES.md", "GPT", (
        "user stories 'Sebagai ..., saya ingin ..., supaya ...' per fitur, "
        "acceptance criteria Given/When/Then, rujukan ke FR-x."
    )),
    ("docs/ARCHITECTURE.md", "Claude", (
        "komponen dan alirannya (diagram mermaid), stack beserta alasan, model "
        "data, kontrak API/antarmuka, struktur folder, keamanan, konfigurasi/env, deployment, strategi testing."
    )),
    ("docs/RISKS.md", "Gemini", (
        "risiko teknis, produk, dan keamanan (dampak, kemungkinan, mitigasi), asumsi "
        "yang belum divalidasi, pertanyaan terbuka untuk Faqih."
    )),
    ("docs/adr/0001-pilihan-stack.md", "Claude", (
        "ADR format Nygard: konteks, keputusan, alternatif yang "
        "ditolak beserta alasannya, konsekuensi."
    )),
    ("docs/TASKS.md", "Claude", (
        "milestone berurutan; tiap task kecil (maksimal setengah hari) berupa checklist "
        "dengan file yang disentuh, rujukan FR/story, tes yang wajib, definition of done."
    )),
    ("AGENTS.md", "Claude", (
        "instruksi untuk agent coding: ringkasan proyek, peta dokumen di docs/, perintah "
        "setup/build/test/run, konvensi kode, struktur folder, aturan wajib (kerjakan docs/TASKS.md berurutan, "
        "tulis tes dulu, jangan menambah fitur di luar PRD, centang task di TASKS.md setelah selesai, tanya "
        "kalau ada yang ambigu)."
    )),
    ("README.md", "Gemini", (
        "apa proyek ini, status (tahap perencanaan), cara mulai dengan agent coding "
        "(clone, buka Claude Code/opencode, minta kerjakan task pertama), daftar dokumen."
    )),
]
STATIC_FILES = {"CLAUDE.md": "@AGENTS.md\n"}


def parse_command(text: str):
    """('dokumen'|'desain'|None, rest) from the user's latest message."""
    match = re.match(r"\s*/(dokumen|desain)(?:\s+(.*))?\s*$", text, re.IGNORECASE | re.DOTALL)
    if not match:
        return None, text
    return match.group(1).lower(), (match.group(2) or "").strip()


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9_.]+", "-", text.lower()).strip("-.")[:60]


def strip_fence(text: str) -> str:
    """Drop one code fence wrapping the whole text (models sometimes wrap markdown output)."""
    match = re.match(r"^\s*```[\w-]*\n(.*)\n```\s*$", text, re.DOTALL)
    return match.group(1).strip() if match and "\n```" not in match.group(1) else text.strip()


def is_ok(review: str) -> bool:
    return review.strip().rstrip(".").upper() == "OK"


def message_text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, list):
        return "\n".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content or ""


def conversation_text(history: list) -> str:
    labels = {"user": "Faqih", "assistant": "Arka"}
    return "\n\n".join(f"[{labels.get(m.get('role'), m.get('role'))}]: {message_text(m)}" for m in history
                       if m.get("role") in labels)


def find_repo(history: list):
    for message in reversed(history):
        match = re.findall(r"\*\*Repo:\*\* https://github\.com/([\w.-]+/[\w.-]+)", message_text(message))
        if match:
            return match[-1]
    return None


def extract_html(text: str):
    blocks = re.findall(r"```html\s*\n(.*?)\n```", text, re.DOTALL)
    return blocks[-1].strip() if blocks else None


def last_html(history: list):
    for message in reversed(history):
        if message.get("role") == "assistant" and extract_html(message_text(message)):
            return extract_html(message_text(message))
    return None


def system_message(context: list, rules: str) -> dict:
    """Merge the chat's system prompt (persona) with the rules: some providers reject two system messages."""
    texts = [m["content"] for m in context if isinstance(m.get("content"), str)]
    return {"role": "system", "content": "\n\n".join(texts + [rules])}


def discussion_messages(transcript: list, rnd) -> list:
    """The discussion so far as one user message appended after the question."""
    if not transcript:
        return []
    lines = "\n\n".join(f"[{name}]: {text}" for name, text in transcript)
    tail = f"\n\nSekarang giliranmu (ronde {rnd})." if rnd else "\n\nTulis kesimpulannya."
    return [{"role": "user", "content": f"Diskusi sejauh ini:\n\n{lines}{tail}"}]


def short_role(role: str) -> str:
    return role.split(" (")[0]


class Pipe:
    class Valves(BaseModel):
        ROUTER_URL: str = Field(default="http://127.0.0.1:20128/v1")
        ROUTER_KEY: str = Field(default="")
        PARTICIPANTS: str = Field(
            default="Claude=cc/claude-sonnet-5-5|arsitek teknis (desain sistem, stack, kelayakan),"
            "GPT=cx/gpt-6.2-sol|product manager (masalah user, MVP, prioritas),"
            "Gemini=ag/gemini-3.8-flash-tiered;ds/deepseek-v4-pro;cbai/glm-5.2|devil's advocate (risiko, alternatif, ide yang lebih "
            "sederhana)",
            description="Nama=model_id[;cadangan]|peran, dipisah koma, urutan giliran bicara",
        )
        ROUNDS: int = Field(default=2, ge=1, le=4)
        SUMMARIZER: str = Field(default="Claude", description="Nama peserta yang menulis kesimpulan")
        DESIGNER: str = Field(default="Claude", description="Nama peserta yang membuat prototipe")
        DESIGN_FALLBACK: str = Field(default="cx/gpt-6.2-sol", description="Kalau model desainer gagal")
        TASK_MODEL: str = Field(default="ag/gemini-3.8-flash-tiered;ds/deepseek-v4-flash", description="Judul/tag chat")
        GITHUB_TOKEN: str = Field(default="", description="Fine-grained PAT: Administration + Contents write")
        TG_TOKEN: str = Field(default="")
        TG_CHAT: str = Field(default="")

    def __init__(self):
        self.valves = self.Valves()

    def participants(self) -> list:
        """(name, model spec, role) per participant from 'Name=model[;fallback]|role' entries."""
        panel = []
        for entry in self.valves.PARTICIPANTS.split(","):
            if "=" not in entry:
                continue
            name, rest = entry.split("=", 1)
            model, _, role = rest.partition("|")
            panel.append((name.strip(), model.strip(), role.strip() or DEFAULT_ROLE))
        return panel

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
                    got_text, used["model"] = True, candidate
                    yield chunk
                if got_text:
                    return
                error = RuntimeError("jawaban kosong")
            except Exception as e:
                if got_text:
                    raise
                error = e
        raise RuntimeError(f"semua model gagal: {error}")

    async def complete(self, session, spec: str, messages: list) -> tuple:
        used = {}
        text = "".join([c async for c in self.speak(session, spec, messages, used)])
        return text.strip(), used.get("model")

    async def pipe(self, body: dict, __task__=None, __event_emitter__=None):
        timeout = aiohttp.ClientTimeout(total=1500, sock_read=600)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            if __task__:  # title/tags/follow-ups: one cheap call, no discussion
                yield (await self.complete(session, self.valves.TASK_MODEL, body["messages"]))[0]
                return
            messages = body.get("messages", [])
            context = [m for m in messages if m.get("role") == "system"]
            history = [m for m in messages if m.get("role") != "system"]
            command, arg = parse_command(message_text(history[-1]) if history else "")

            async def status(text, done=False):
                if __event_emitter__:
                    await __event_emitter__({"type": "status", "data": {"description": text, "done": done}})

            if command == "dokumen":
                run = self.documents(session, context, history[:-1], arg, status)
            elif command == "desain":
                run = self.design(session, context, history[:-1], arg, status)
            else:
                run = self.panel(session, context, history)
            async for chunk in run:
                yield chunk
            await status("Selesai", done=True)

    async def panel(self, session, context, history):
        panel = self.participants()
        transcript = []  # (name, text)
        for rnd in range(1, self.valves.ROUNDS + 1):
            yield f"\n\n---\n**Ronde {rnd}**\n"
            for name, model, role in panel:
                others = ", ".join(p[0] for p in panel if p[0] != name)
                rules = TURN_RULES.format(name=name, others=others, role=role)
                prompt = [system_message(context, rules)] + history + discussion_messages(transcript, rnd)
                yield f"\n\n**{name}** ({short_role(role)})\n\n"
                text, used = "", {}
                try:
                    async for chunk in self.speak(session, model, prompt, used):
                        text += chunk
                        yield chunk
                    yield f"\n\n<sub>via `{used.get('model')}`</sub>"
                except Exception as e:
                    yield f"_({name} gagal menjawab: {e})_"
                if text.strip():
                    transcript.append((name, text.strip()))

        if not transcript:
            yield "\n\nSemua peserta gagal menjawab. Coba lagi nanti."
            return
        summarizer = self.member(self.valves.SUMMARIZER)
        yield "\n\n---\n## Hasil panel\n\n"
        prompt = [system_message(context, SUMMARY_RULES)] + history + discussion_messages(transcript, None)
        try:
            async for chunk in self.speak(session, summarizer[1], prompt, {}):
                yield chunk
        except Exception as e:
            yield f"_(Kesimpulan gagal: {e})_"

    def member(self, name: str) -> tuple:
        panel = self.participants()
        return next((p for p in panel if p[0] == name), panel[0])

    async def review_round(self, session, context, author, reviewers, rules_for, material):
        """Parallel reviews by every reviewer; returns [(name, review text)]."""
        async def one(name, spec, role):
            prompt = [system_message(context, rules_for(name, role)), {"role": "user", "content": material}]
            try:
                return name, (await self.complete(session, spec, prompt))[0]
            except Exception as e:
                return name, f"(gagal mereview: {e})"
        return await asyncio.gather(*(one(n, s, r) for n, s, r in reviewers if n != author))

    async def documents(self, session, context, history, repo_arg, status):
        convo = conversation_text(history)
        if not convo.strip():
            yield "Belum ada percakapan ide. Diskusikan idenya dulu, lalu ketik `/dokumen nama-repo`."
            return
        panel = self.participants()
        final = {}  # path -> content
        yield "## Menyusun dokumen proyek\n\nTiap dokumen ditulis satu anggota panel, direview dua lainnya, lalu direvisi.\n"
        for index, (path, drafter_name, brief) in enumerate(DOCS, 1):
            name, spec, role = self.member(drafter_name)
            done_docs = "\n\n".join(f"===== {p} =====\n{c}" for p, c in final.items()) or "(belum ada)"
            material = f"Percakapan perencanaan:\n\n{convo}\n\nDokumen final sejauh ini:\n\n{done_docs}"
            yield f"\n\n---\n### {index}/{len(DOCS)} `{path}`\n"
            await status(f"{name} menulis {path} ({index}/{len(DOCS)})")
            try:
                draft = strip_fence((await self.complete(session, spec, [
                    system_message(context, DRAFT_RULES.format(name=name, role=role, path=path, brief=brief)),
                    {"role": "user", "content": material}]))[0])
            except Exception as e:
                yield f"_({name} gagal menulis: {e}. Dokumen dilewati.)_"
                continue
            yield f"Ditulis **{name}** ({short_role(role)}).\n"
            await status(f"Review {path}")
            reviews = await self.review_round(
                session, context, name, panel,
                lambda n, r, p=path, a=name, b=brief: REVIEW_RULES.format(name=n, role=r, path=p, author=a, brief=b),
                f"{material}\n\n===== {path} (draft {name}) =====\n{draft}")
            for reviewer, text in reviews:
                yield f"\n**{reviewer}:** {text}\n"
            notes = [(n, t) for n, t in reviews if not is_ok(t) and not t.startswith("(gagal")]
            if notes:
                await status(f"{name} merevisi {path}")
                feedback = "\n\n".join(f"[{n}]: {t}" for n, t in notes)
                try:
                    draft = strip_fence((await self.complete(session, spec, [
                        system_message(context, REVISE_RULES.format(name=name, role=role, path=path)),
                        {"role": "user", "content": f"{material}\n\n===== Draft {path} =====\n{draft}\n\n"
                                                    f"===== Review =====\n{feedback}"}]))[0])
                    yield f"\n_Direvisi {name}._\n"
                except Exception as e:
                    yield f"\n_(Revisi gagal: {e}. Draft awal dipakai.)_\n"
            final[path] = draft
            yield f"\n<details><summary>Lihat {path}</summary>\n\n{draft}\n\n</details>\n"

        if not final:
            yield "\n\nTidak ada dokumen yang berhasil ditulis."
            return
        files = {**final, **STATIC_FILES}
        async for chunk in self.publish(session, files, repo_arg, convo, status,
                                        "docs: add project documents for coding agents"):
            yield chunk

    async def design(self, session, context, history, instruction, status):
        convo = conversation_text(history)
        name, spec, role = self.member(self.valves.DESIGNER)
        spec = ";".join(dict.fromkeys(spec.split(";") + self.valves.DESIGN_FALLBACK.split(";")))
        previous = last_html(history)
        material = f"Percakapan dan dokumen proyek:\n\n{convo}\n\nInstruksi desain dari Faqih: {instruction or '-'}"
        if previous:
            material += f"\n\nPrototipe sebelumnya (perbaiki sesuai instruksi, pertahankan yang sudah baik):\n" \
                        f"```html\n{previous}\n```"
        yield "## Prototipe\n"
        await status(f"{name} membuat prototipe")
        try:
            html = extract_html((await self.complete(session, spec, [
                system_message(context, HTML_RULES.format(name=name, role=role)),
                {"role": "user", "content": material}]))[0])
        except Exception as e:
            yield f"_({name} gagal membuat prototipe: {e})_"
            return
        if not html:
            yield f"_({name} tidak mengeluarkan HTML. Coba `/desain` lagi.)_"
            return
        yield f"Dibuat **{name}** ({short_role(role)}).\n"
        await status("Review prototipe")
        reviews = await self.review_round(session, context, name, self.participants(),
                                          lambda n, r: HTML_REVIEW_RULES.format(name=n, role=r),
                                          f"{material}\n\n===== Prototipe =====\n```html\n{html}\n```")
        for reviewer, text in reviews:
            yield f"\n**{reviewer}:** {text}\n"
        notes = [(n, t) for n, t in reviews if not is_ok(t) and not t.startswith("(gagal")]
        if notes:
            await status(f"{name} merevisi prototipe")
            feedback = "\n\n".join(f"[{n}]: {t}" for n, t in notes)
            try:
                revised = extract_html((await self.complete(session, spec, [
                    system_message(context, HTML_REVISE_RULES.format(name=name, role=role)),
                    {"role": "user", "content": f"{material}\n\n===== Prototipe =====\n```html\n{html}\n```\n\n"
                                                f"===== Review =====\n{feedback}"}]))[0])
                html = revised or html
                yield f"\n_Direvisi {name}._\n"
            except Exception as e:
                yield f"\n_(Revisi gagal: {e}. Versi awal dipakai.)_\n"
        yield f"\n```html\n{html}\n```\n"
        repo = find_repo(history)
        if repo:
            async for chunk in self.publish(session, {"prototype/index.html": html + "\n"}, repo.split("/")[1],
                                            convo, status, "feat: add html prototype"):
                yield chunk
        else:
            yield "\n_Belum ada repo di chat ini (jalankan `/dokumen` dulu), jadi prototipe hanya ada di chat._"

    async def publish(self, session, files: dict, repo_arg, convo, status, message):
        """Commit files to Fqih's private repo and announce it; the chat keeps working without a token."""
        if not self.valves.GITHUB_TOKEN:
            yield "\n\n---\n_Token GitHub belum diatur, jadi file belum di-commit. Salin dari chat ini._"
            return
        name = slugify(repo_arg)
        if not name:
            prompt = [{"role": "user", "content": "Beri nama repo GitHub kebab-case, 2-4 kata bahasa Inggris, untuk "
                                                  f"proyek ini. Jawab namanya saja.\n\n{convo[-6000:]}"}]
            try:
                name = slugify((await self.complete(session, self.valves.TASK_MODEL, prompt))[0])
            except Exception:
                name = ""
            name = name or "arka-project"
        await status(f"Commit ke GitHub: {name}")
        try:
            full, url = await self.commit(session, name, files, message)
        except Exception as e:
            yield f"\n\n---\n_Commit ke GitHub gagal: {e}. File tetap ada di chat._"
            return
        yield (f"\n\n---\n**Repo:** {url}\n\n{len(files)} file di-commit. Mulai:\n"
               f"```bash\ngit clone git@github.com:{full}.git && cd {name}\n"
               f"claude \"Baca AGENTS.md dan docs/, lalu kerjakan task pertama di docs/TASKS.md\"\n```")
        await self.notify(session, f"Arka Konsultan: {len(files)} file di-commit ke {url}")

    async def commit(self, session, name: str, files: dict, message: str) -> tuple:
        """Create the private repo if needed and add all files in one commit on main."""
        api = "https://api.github.com"
        headers = {"Authorization": f"Bearer {self.valves.GITHUB_TOKEN}", "Accept": "application/vnd.github+json"}

        async def call(method, path, payload=None, ok=(200, 201)):
            async with session.request(method, api + path, json=payload, headers=headers) as resp:
                data = await resp.json(content_type=None)
                if resp.status not in ok:
                    raise RuntimeError(f"{method} {path}: HTTP {resp.status} {str(data)[:200]}")
                return resp.status, data

        owner = (await call("GET", "/user"))[1]["login"]
        full = f"{owner}/{name}"
        status_code, _ = await call("POST", "/user/repos", {"name": name, "private": True}, ok=(201, 422))
        if status_code == 422:  # exists already: commit on top of it
            existing = (await call("GET", f"/repos/{full}"))[1]
            if existing.get("private") is not True:  # never push private conversation notes into a public repo
                raise RuntimeError(f"repo {full} sudah ada dan bukan private, pakai nama lain")
        stamp = {"author": AUTHOR, "committer": AUTHOR}
        code, ref = await call("GET", f"/repos/{full}/git/ref/heads/main", ok=(200, 404, 409))
        if code != 200:  # empty repo: the Git data API needs one commit first
            first, content = next(iter(files.items()))
            await call("PUT", f"/repos/{full}/contents/{first}", {
                "message": message, "branch": "main", **stamp,
                "content": base64.b64encode(content.encode()).decode()})
            files = dict(list(files.items())[1:])
            if not files:
                return full, f"https://github.com/{full}"
            ref = (await call("GET", f"/repos/{full}/git/ref/heads/main"))[1]
        parent = ref["object"]["sha"]
        base_tree = (await call("GET", f"/repos/{full}/git/commits/{parent}"))[1]["tree"]["sha"]
        tree = (await call("POST", f"/repos/{full}/git/trees", {"base_tree": base_tree, "tree": [
            {"path": p, "mode": "100644", "type": "blob", "content": c} for p, c in files.items()]}))[1]
        new = (await call("POST", f"/repos/{full}/git/commits", {
            "message": message, "tree": tree["sha"], "parents": [parent], **stamp}))[1]
        await call("PATCH", f"/repos/{full}/git/refs/heads/main", {"sha": new["sha"]})
        return full, f"https://github.com/{full}"

    async def notify(self, session, text: str):
        if not (self.valves.TG_TOKEN and self.valves.TG_CHAT):
            return
        try:
            await session.post(f"https://api.telegram.org/bot{self.valves.TG_TOKEN}/sendMessage",
                               json={"chat_id": self.valves.TG_CHAT, "text": text})
        except Exception:
            pass  # notification is best effort; the chat already shows the result
