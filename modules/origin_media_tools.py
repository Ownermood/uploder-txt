"""Safe manual media utilities exposed from the Origin / Graphy menu.

These utilities are deliberately separate from the authenticated Origin course
extractor. They accept public, non-DRM direct media URLs and PDFs for which the
user supplies the correct password. They do not bypass DRM or access controls.
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from pypdf import PdfReader, PdfWriter
import yt_dlp

MAX_VIDEO_BYTES = 1024 * 1024 * 1024
MAX_PDF_BYTES = 100 * 1024 * 1024
ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".m3u8"}


def _safe_public_media_url(url: str) -> str:
    value = (url or "").strip()
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Valid http:// or https:// media URL bhejein.")
    if parsed.username or parsed.password:
        raise ValueError("URL ke andar username/password allowed nahi hai.")
    if (Path(parsed.path).suffix or "").lower() not in ALLOWED_VIDEO_EXTENSIONS:
        raise ValueError("Sirf direct .mp4 ya standard non-DRM .m3u8 link supported hai.")
    host = parsed.hostname.rstrip(".")
    try:
        addresses = {ipaddress.ip_address(host)}
    except ValueError:
        try:
            addresses = {
                ipaddress.ip_address(item[4][0])
                for item in socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
            }
        except OSError as exc:
            raise ValueError("Media host resolve nahi hua. Link check karein.") from exc
    if not addresses or any(
        addr.is_private or addr.is_loopback or addr.is_link_local or addr.is_reserved or addr.is_multicast or addr.is_unspecified
        for addr in addresses
    ):
        raise ValueError("Private/internal network media URLs allowed nahi hain.")
    return value


def download_public_video(url: str, output_dir: str) -> tuple[str, str]:
    """Download one public, non-DRM MP4 or standard HLS stream using yt-dlp."""
    url = _safe_public_media_url(url)
    os.makedirs(output_dir, exist_ok=True)
    options = {
        "outtmpl": os.path.join(output_dir, "%(title).80s-%(id)s.%(ext)s"),
        "format": "bv*+ba/b",
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "retries": 5,
        "fragment_retries": 8,
        "concurrent_fragment_downloads": 4,
        "socket_timeout": 30,
        "max_filesize": MAX_VIDEO_BYTES,
        "overwrites": False,
    }
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=True)
    except Exception as exc:
        raise RuntimeError(
            "Video download fail hua. Link public aur non-DRM hona chahiye; "
            "DRM/protected streams supported nahi hain."
        ) from exc

    candidates = []
    for entry in os.scandir(output_dir):
        if entry.is_file() and not entry.name.endswith((".part", ".ytdl", ".json")):
            if os.path.getsize(entry.path) > 0:
                candidates.append(entry.path)
    if not candidates:
        raise RuntimeError("Download ke baad video file nahi mili.")
    candidates.sort(key=os.path.getmtime, reverse=True)
    path = candidates[0]
    if os.path.getsize(path) > MAX_VIDEO_BYTES:
        os.remove(path)
        raise ValueError("Video 1 GB limit se badi hai.")
    title = str((info or {}).get("title") or Path(path).stem)
    return path, title


def unlock_pdf_file(input_path: str, password: str, output_path: str) -> str:
    """Create an unlocked PDF copy only when the supplied password is valid."""
    if not os.path.isfile(input_path):
        raise FileNotFoundError("PDF file nahi mili.")
    if os.path.getsize(input_path) > MAX_PDF_BYTES:
        raise ValueError("PDF 100 MB limit se badi hai.")
    with open(input_path, "rb") as source:
        if source.read(5) != b"%PDF-":
            raise ValueError("Uploaded file valid PDF nahi hai.")

    reader = PdfReader(input_path, strict=False)
    if reader.is_encrypted:
        try:
            result = reader.decrypt(password or "")
        except Exception as exc:
            raise ValueError("PDF password accept nahi hua.") from exc
        if not result:
            raise ValueError("Galat PDF password. Sahi password daal kar dobara try karein.")

    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    if reader.metadata:
        metadata = {
            str(key): str(value)
            for key, value in reader.metadata.items()
            if value is not None and str(key).startswith("/")
        }
        if metadata:
            writer.add_metadata(metadata)

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix=".pdf-unlock-", suffix=".pdf", dir=os.path.dirname(os.path.abspath(output_path)))
    os.close(fd)
    try:
        with open(temp_path, "wb") as target:
            writer.write(target)
        check = PdfReader(temp_path, strict=False)
        if check.is_encrypted or len(check.pages) != len(reader.pages):
            raise RuntimeError("Unlocked PDF verification failed.")
        os.replace(temp_path, output_path)
    finally:
        if os.path.exists(temp_path):
            os.remove(temp_path)
    return output_path
