"""Yuklash strategiyalari: yt-dlp va oqim manbalarini saralash."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from urllib.parse import urlparse

from .sniffer import SniffResult
from .utils import Cancelled, DownloadError, UserError, human_size

log = logging.getLogger(__name__)


def _final_path(info: dict, work_dir: Path) -> Path | None:
    downloads = info.get("requested_downloads") or []
    for item in downloads:
        value = item.get("filepath")
        if value:
            path = Path(value)
            if path.exists():
                return path
    for key in ("filepath", "_filename"):
        value = info.get(key)
        if value and Path(value).exists():
            return Path(value)
    candidate = work_dir / f"{info.get('title') or 'video'}.mp4"
    return candidate if candidate.exists() else None


async def try_ytdlp(
    url: str,
    work_dir: Path,
    *,
    max_seconds: int,
    job=None,
    headers: dict[str, str] | None = None,
) -> tuple[Path, str, float | None] | None:
    """yt-dlp bilan to'g'ridan-to'g'ri yuklab ko'radi.

    Sayt qo'llab-quvvatlanmasa None qaytaradi (bu xato emas).
    """
    try:
        from yt_dlp import YoutubeDL
        from yt_dlp.utils import DownloadError as YtdlpError
    except ImportError as exc:  # pragma: no cover
        raise DownloadError("yt-dlp o'rnatilmagan.") from exc

    def hook(data: dict) -> None:
        if job is not None and job.cancelled:
            raise Cancelled()
        if job is None:
            return
        status = data.get("status")
        if status == "downloading":
            total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
            done = data.get("downloaded_bytes") or 0
            if total:
                job.update(
                    stage=None,
                    percent=min(99.0, 100.0 * done / total),
                    detail=f"{human_size(done)} / {human_size(total)}",
                )
            else:
                job.update(stage=None, percent=None, detail=human_size(done))
        elif status == "finished":
            job.update(stage=None, percent=99.0, detail="Birlashtirilmoqda…")

    def work() -> tuple[Path | None, str, float | None]:
        opts: dict = {
            "outtmpl": str(work_dir / "%(title).100B.%(ext)s"),
            "format": "bv*+ba/b",
            "merge_output_format": "mp4",
            "noplaylist": True,
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "retries": 2,
            "fragment_retries": 3,
            "socket_timeout": 25,
            "concurrent_fragment_downloads": 4,
            "overwrites": True,
            "cachedir": False,
            "windowsfilenames": True,
            "progress_hooks": [hook],
        }
        if headers:
            opts["http_headers"] = headers
        with YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if not info:
                return None, "", None
            if info.get("entries"):
                entries = [item for item in info["entries"] if item]
                if not entries:
                    return None, "", None
                info = entries[0]
            title = str(info.get("title") or "").strip()
            duration = info.get("duration")
            return (
                _final_path(info, work_dir),
                title,
                float(duration) if duration else None,
            )

    try:
        path, title, duration = await asyncio.to_thread(work)
    except Cancelled:
        raise
    except YtdlpError as exc:
        log.info("yt-dlp qo'llamadi: %s", exc)
        return None
    if path is None:
        return None
    if duration and duration > max_seconds + 5:
        path.unlink(missing_ok=True)
        raise UserError(
            f"Video {int(duration)}s — ruxsat etilgan {max_seconds}s dan uzun. "
            "MAX_VIDEO_SECONDS ni oshiring."
        )
    log.info("yt-dlp yukladi: %s", path)
    return path, title or "video", duration


def rank_sources(sniffed: SniffResult) -> list[tuple[str, dict[str, str]]]:
    """Manba nomzodlarini sifat ehtimoli bo'yicha saralaydi."""

    def score(value: str) -> int:
        path = urlparse(value).path.lower()
        points = 0
        if ".m3u8" in path:
            points += 10
        if "master" in path:
            points += 15
        if ".mpd" in path:
            points += 5
        if "index" in path:
            points += 3
        return points

    ordered = sorted(dict.fromkeys(sniffed.manifests), key=score, reverse=True)
    sources = [(value, sniffed.headers_for(value)) for value in ordered]
    for value in dict.fromkeys(sniffed.directs):
        sources.append((value, sniffed.headers_for(value)))
    return sources
