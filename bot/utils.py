from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import re
import socket
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


class UserError(Exception):
    """Xato matni foydalanuvchiga ko'rsatiladi."""


class DownloadError(Exception):
    """Yuklash bosqichidagi texnik xato."""


class Cancelled(Exception):
    """Foydalanuvchi bekor qildi."""


_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)
_BAD_CHARS = re.compile(r'[\\/:*?"<>|\r\n\t\x00-\x1f]+')
# ko'rinmas belgilar: zero-width space, BOM, soft hyphen
_INVISIBLE_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff\u00ad]")
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_DOMAIN_RE = re.compile(
    r"^(?:www\.)?[a-z0-9][a-z0-9-]*(?:\.[a-z0-9][a-z0-9-]*)+(?:[/?#]\S*)?$",
    re.IGNORECASE,
)
_TRAILING = ".,;:!?'\")]}>»”’"


def extract_url(text: str) -> str:
    """Xabar matnidan havolani ajratib oladi.

    Forward qilingan xabarlarda havola bilan birga sarlavha/izoh matni ham
    keladi — shu holatda butun matnni havola deb hisoblash xato beradi.
    """
    raw = _INVISIBLE_RE.sub("", text or "").strip()
    match = _URL_IN_TEXT_RE.search(raw)
    if match:
        return match.group(0).rstrip(_TRAILING)
    for token in raw.split():
        candidate = token.rstrip(_TRAILING)
        if _DOMAIN_RE.match(candidate):
            return candidate
    return raw


def normalize_url(text: str) -> str:
    raw = _INVISIBLE_RE.sub("", (text or "")).strip()
    if not raw:
        raise UserError("Havola bo'sh.")
    if len(raw) > 2048:
        raise UserError("Havola juda uzun (2048 belgidan oshmasligi kerak).")
    if not _SCHEME_RE.match(raw):
        raw = "https://" + raw
    if re.search(r"\s", raw):
        raise UserError("Havolada bo'sh joy bor — toza havolani yuboring.")
    parts = urlsplit(raw)
    if parts.scheme.lower() not in {"http", "https"}:
        raise UserError("Faqat http:// yoki https:// havolalar qabul qilinadi.")
    host = parts.hostname
    if not host:
        raise UserError("Havolada domen topilmadi.")
    if host == "localhost" or host.endswith(".local"):
        raise UserError("Ichki tarmoq manzillariga ruxsat yo'q.")
    return urlunsplit(parts._replace(scheme=parts.scheme.lower(), fragment=""))


async def ensure_public_host(url: str) -> None:
    """SSRF himoyasi: domen ommaviy IP ga yechilishini tekshiradi."""
    host = urlsplit(url).hostname or ""
    if host == "localhost" or host.endswith(".local"):
        raise UserError("Ichki tarmoq manzillariga ruxsat yo'q.")
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise UserError(f"Domen topilmadi: {host}") from exc
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            continue
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            raise UserError("Ichki tarmoq manzillariga ruxsat yo'q.")


def safe_name(value: str | None, fallback: str = "video", limit: int = 90) -> str:
    text = _BAD_CHARS.sub(" ", value or "")
    text = re.sub(r"\s+", " ", text).strip(" .-_")
    text = text[:limit].strip(" .-_")
    return text or fallback


def human_size(num: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if abs(num) < 1024 or unit == "GB":
            return f"{int(num)} B" if unit == "B" else f"{num:.1f} {unit}"
        num /= 1024
    return f"{num:.1f} GB"


def human_duration(seconds: float | None) -> str:
    if not seconds or seconds <= 0:
        return "—"
    total = int(round(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def progress_bar(percent: float, width: int = 12) -> str:
    filled = max(0, min(width, int(round(width * percent / 100))))
    return "▰" * filled + "▱" * (width - filled)


async def run_cmd(
    cmd: list[str], *, timeout: float, cwd: Path | None = None
) -> tuple[int, str, str]:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=str(cwd) if cwd else None,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        with contextlib.suppress(Exception):
            await proc.wait()
        raise
    return (
        proc.returncode or 0,
        out.decode("utf-8", "replace"),
        err.decode("utf-8", "replace"),
    )
