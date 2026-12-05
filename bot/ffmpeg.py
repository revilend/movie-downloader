from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
import re
from pathlib import Path
from typing import TYPE_CHECKING

import imageio_ffmpeg

from .utils import DownloadError, human_duration, run_cmd

if TYPE_CHECKING:  # pragma: no cover
    from .progress import Job

_DURATION_RE = re.compile(r"Duration:\s*(\d+):(\d{2}):(\d{2}(?:\.\d+)?)")
_TIME_RE = re.compile(r"time=(\d+):(\d{2}):(\d{2}(?:\.\d+)?)")

log = logging.getLogger(__name__)


@functools.lru_cache(maxsize=1)
def ffmpeg_bin() -> str:
    """imageio-ffmpeg bilan kelgan statik ffmpeg yo'li."""
    return imageio_ffmpeg.get_ffmpeg_exe()


def parse_duration(text: str) -> float | None:
    match = _DURATION_RE.search(text)
    if not match:
        return None
    hours, minutes, seconds = int(match.group(1)), int(match.group(2)), float(match.group(3))
    return hours * 3600 + minutes * 60 + seconds


async def probe_duration(path: Path) -> float | None:
    proc = await asyncio.create_subprocess_exec(
        ffmpeg_bin(),
        "-hide_banner",
        "-nostdin",
        "-i",
        str(path),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, err = await proc.communicate()
    return parse_duration(err.decode("utf-8", "replace"))


async def stream_duration(path: Path) -> float | None:
    """Faylni qayta kodlamasdan, oxirgi vaqt belgisidan davomiylikni oladi."""
    code, _, err = await run_cmd(
        [
            ffmpeg_bin(),
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "info",
            "-i",
            str(path),
            "-c",
            "copy",
            "-f",
            "null",
            "-",
        ],
        timeout=300,
    )
    matches = _TIME_RE.findall(err)
    if code not in (0, 1) or not matches:
        return None
    hours, minutes, seconds = matches[-1]
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


async def remux_webm(source: Path, out: Path) -> Path | None:
    """MediaRecorder yozuvida Duration bo'lmaydi — qayta muxlab tuzatadi."""
    with contextlib.suppress(OSError):
        out.unlink()
    code, _, err = await run_cmd(
        [
            ffmpeg_bin(),
            "-hide_banner",
            "-nostdin",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(source),
            "-c",
            "copy",
            str(out),
        ],
        timeout=300,
    )
    if code != 0 or not out.exists() or out.stat().st_size == 0:
        log.warning("webm qayta muxlanmadi: %s", err.strip()[:300])
        with contextlib.suppress(OSError):
            out.unlink()
        return None
    return out


async def _run_ffmpeg(
    source: str,
    out: Path,
    *,
    headers: dict[str, str] | None,
    max_seconds: int,
    progress: "Job | None",
    extra: list[str],
) -> None:
    cmd = [
        ffmpeg_bin(),
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "info",
        "-nostats",
        "-progress",
        "pipe:1",
        "-y",
    ]
    if headers:
        user_agent = headers.get("User-Agent") or headers.get("user-agent")
        if user_agent:
            cmd += ["-user_agent", user_agent]
        blob = "".join(
            f"{key}: {value}\r\n"
            for key, value in headers.items()
            if value and key.lower() != "user-agent"
        )
        if blob:
            cmd += ["-headers", blob]
    cmd += [
        "-protocol_whitelist",
        "file,http,https,tcp,tls,crypto",
        "-allowed_extensions",
        "ALL",
        "-rw_timeout",
        "30000000",
        "-i",
        source,
        "-t",
        str(int(max_seconds)),
        "-map",
        "0:v:0?",
        "-map",
        "0:a:0?",
        "-c",
        "copy",
        *extra,
        "-movflags",
        "+faststart",
        str(out),
    ]

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    assert proc.stdout is not None and proc.stderr is not None
    tail: list[str] = []
    total = 0.0

    async def read_stdout() -> None:
        nonlocal total
        async for raw in proc.stdout:  # type: ignore[union-attr]
            key, _, value = raw.decode("utf-8", "replace").strip().partition("=")
            if key not in {"out_time_us", "out_time_ms"}:
                continue
            try:
                seconds = max(0.0, int(value) / 1_000_000)
            except ValueError:
                continue
            if progress is None:
                continue
            if total > 0:
                percent = min(99.0, 100.0 * seconds / total)
                progress.update(
                    stage=None,
                    percent=percent,
                    detail=f"{human_duration(seconds)} / {human_duration(total)}",
                )
            else:
                progress.update(stage=None, percent=None, detail=human_duration(seconds))

    async def read_stderr() -> None:
        nonlocal total
        async for raw in proc.stderr:  # type: ignore[union-attr]
            line = raw.decode("utf-8", "replace").rstrip()
            if line:
                tail.append(line)
                del tail[:-8]
            found = parse_duration(line)
            if found and found > 1:
                total = found

    await asyncio.gather(read_stdout(), read_stderr())
    code = await proc.wait()
    if code != 0 or not out.exists() or out.stat().st_size == 0:
        reason = " ".join(item for item in tail[-4:] if item) or f"ffmpeg kod {code}"
        raise DownloadError(reason)


async def download_stream(
    source: str,
    out: Path,
    *,
    headers: dict[str, str] | None = None,
    max_seconds: int = 3600,
    progress: "Job | None" = None,
) -> float | None:
    """HLS/DASH/fayl manbasini ffmpeg bilan mp4 ga yuklaydi.

    Avval oqimni o'zgartirmasdan (copy) oladi, audio mos kelmasa
    audioni AAC ga o'giradi. Muvaffaqiyatli bo'lsa davomiylikni qaytaradi.
    """
    attempts: list[list[str]] = [
        [],
        ["-c:a", "aac", "-b:a", "192k"],
    ]
    last_error = "noma'lum xato"
    for extra in attempts:
        with contextlib.suppress(OSError):
            out.unlink()
        try:
            await _run_ffmpeg(
                source,
                out,
                headers=headers,
                max_seconds=max_seconds,
                progress=progress,
                extra=extra,
            )
        except DownloadError as exc:
            last_error = str(exc)
            continue
        duration = await probe_duration(out)
        if duration and duration > 1.0:
            return duration
        last_error = "ffmpeg bo'sh fayl yaratdi"
    raise DownloadError(last_error)
