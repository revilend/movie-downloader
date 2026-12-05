"""Uch bosqichli zanjir: yt-dlp -> oqim (ffmpeg) -> real vaqtda yozib olish."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

from .capture import record_page
from .config import Config
from .ffmpeg import download_stream
from .progress import Job
from .sniffer import sniff
from .strategies import rank_sources, try_ytdlp
from .utils import (
    Cancelled,
    DownloadError,
    UserError,
    ensure_public_host,
    human_duration,
)

log = logging.getLogger(__name__)


@dataclass
class FetchResult:
    path: Path
    title: str
    duration: float | None
    method: str


async def fetch(
    url: str, work_dir: Path, cfg: Config, job: Job, cancelled
) -> FetchResult:
    def check() -> None:
        if cancelled():
            raise Cancelled()

    await ensure_public_host(url)
    check()

    # 1) yt-dlp: eng tez va eng aniq yo'l
    job.update(stage="1/3 · To'g'ridan-to'g'ri yuklash…", percent=0.0, detail="")
    try:
        direct = await try_ytdlp(url, work_dir, max_seconds=cfg.max_seconds, job=job)
    except Cancelled:
        raise
    except DownloadError as exc:
        log.info("yt-dlp xato: %s", exc)
        direct = None
    if direct is not None:
        path, title, duration = direct
        check()
        return FetchResult(path=path, title=title, duration=duration, method="yt-dlp")

    check()

    # 2) sahifadagi oqimni ushlab, ffmpeg bilan yuklash
    job.update(stage="2/3 · Sahifa ochilmoqda…", percent=None, detail="")
    try:
        sniffed = await sniff(url, cfg.sniff_seconds, job)
    except (DownloadError, UserError, Cancelled):
        raise
    except Exception as exc:
        log.exception("sniff kutilmagan xato")
        raise DownloadError(
            f"Sahifani tekshirib bo'lmadi ({type(exc).__name__}): {exc}"
        ) from exc
    check()
    title = sniffed.title.strip() or "video"
    sources = rank_sources(sniffed)

    for index, (source, headers) in enumerate(sources[:6], start=1):
        check()
        job.update(
            stage=f"2/3 · Oqim yuklab olinyapti ({index}/{min(len(sources), 6)})…",
            percent=0.0,
            detail="",
        )
        out = work_dir / f"stream-{index}.mp4"
        try:
            duration = await download_stream(
                source,
                out,
                headers=headers,
                max_seconds=cfg.max_seconds,
                progress=job,
            )
        except DownloadError as exc:
            log.info("oqim ishlamadi (%s): %s", source, exc)
            continue
        if duration and duration > cfg.max_seconds + 5:
            out.unlink(missing_ok=True)
            continue
        log.info("oqim yuklandi: %s (%s)", out, human_duration(duration))
        return FetchResult(path=out, title=title, duration=duration, method="oqim")

    check()

    # 3) oxirgi chora: brauzerda real vaqtda yozib olish
    if cfg.record_fallback:
        job.update(stage="3/3 · Real vaqtda yozib olinyapti…", percent=0.0, detail="")
        out = work_dir / "capture.webm"
        try:
            recorded = await record_page(
                sniffed.url,
                out,
                max_seconds=cfg.max_seconds,
                job=job,
                cancelled=cancelled,
            )
        except DownloadError:
            recorded = None
        if recorded is not None:
            path, duration = recorded
            return FetchResult(
                path=path, title=title, duration=duration, method="ekran yozuvi"
            )

    raise DownloadError(
        "Videoni olishning uddasidan chiqolmadim. Sabablari: sahifa JavaScript "
        "bilan himoyalangan, video DRM (Widevine/PlayReady) bilan shifrlangan "
        "yoki faqat obuna bilan ochiladi. Bunday holatda yozib olish ham "
        "ishlamaydi."
    )
