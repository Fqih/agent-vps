"""
title: Baca URL
description: Membaca isi teks sebuah halaman web publik (lowongan, artikel, dokumentasi).
"""
# Open WebUI runs with --network host, so a fetched page could steer the model at 127.0.0.1 services
# (9Router, hub). Only public addresses are allowed, re-checked on every redirect.
import ipaddress
import socket
import urllib.parse
import urllib.request
from html.parser import HTMLParser

MAX_BYTES = 2_000_000
MAX_CHARS = 20_000
SKIP = {"script", "style", "noscript", "svg", "nav", "footer", "header", "form"}
BLOCK = {"p", "div", "br", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article"}


def is_public_host(host: str) -> bool:
    try:
        addresses = {info[4][0] for info in socket.getaddrinfo(host, None)}
    except (socket.gaierror, UnicodeError):
        return False
    return bool(addresses) and all(ipaddress.ip_address(a.split("%")[0]).is_global for a in addresses)


class _Text(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.title, self._skip, self._in_title = [], "", 0, False

    def handle_starttag(self, tag, attrs):
        if tag in SKIP:
            self._skip += 1
        self._in_title = tag == "title"
        if tag in BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in SKIP and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)


def html_to_text(html: str) -> tuple:
    parser = _Text()
    parser.feed(html)
    lines = (" ".join(line.split()) for line in "".join(parser.parts).splitlines())
    return parser.title.strip(), "\n".join(line for line in lines if line)


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not is_public_host(urllib.parse.urlparse(newurl).hostname or ""):
            raise PermissionError(f"redirect ke alamat privat diblokir: {newurl}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Tools:
    def baca_url(self, url: str) -> str:
        """
        Ambil dan baca isi teks halaman web publik, misalnya lowongan kerja, artikel, atau dokumentasi.
        :param url: Alamat lengkap halaman, diawali http:// atau https://
        """
        parsed = urllib.parse.urlparse(url.strip())
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return "URL harus diawali http:// atau https://"
        if not is_public_host(parsed.hostname):
            return "Alamat ini diblokir: hanya situs publik yang boleh dibaca."
        opener = urllib.request.build_opener(_SafeRedirect)
        request = urllib.request.Request(url.strip(), headers={"User-Agent": "Mozilla/5.0 (Arka)"})
        try:
            with opener.open(request, timeout=20) as resp:
                kind = resp.headers.get_content_type()
                raw = resp.read(MAX_BYTES)
                charset = resp.headers.get_content_charset() or "utf-8"
        except PermissionError as e:
            return str(e)
        except Exception as e:  # network errors are reported to the model, not raised into the chat
            return f"Gagal membuka {url}: {e}"
        body = raw.decode(charset, "replace")
        if kind == "text/html":
            title, text = html_to_text(body)
        elif kind.startswith("text/") or kind in ("application/json", "application/xml"):
            title, text = "", body
        else:
            return f"Jenis konten {kind} tidak bisa dibaca sebagai teks."
        cut = " (dipotong)" if len(text) > MAX_CHARS else ""
        return f"Judul: {title or '-'}\nURL: {url}\n\n{text[:MAX_CHARS]}{cut}"
