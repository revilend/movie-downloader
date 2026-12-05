"""Sahifadagi video oqimini (HLS/DASH yoki to'g'ridan-to'g'ri mp4) ushlash.

Bu modul Playwright bilan sahifani ochadi, video pleyerini ishga tushirishga
urinadi va tarmoq so'rovlaridan oqim manzillarini yig'adi. DRM yo'q, faqat
ochiq (shifrlanmagan yoki AES-128 kalitli) oqimlar olinadi.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass, field
from urllib.parse import urlparse

from .utils import DownloadError

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

MANIFEST_SUFFIXES = (".m3u8", ".mpd")
DIRECT_SUFFIXES = (".mp4", ".m4v", ".webm", ".mkv", ".mov", ".flv")
SEGMENT_SUFFIXES = (".ts", ".m4s", ".m4a", ".aac", ".cmfv", ".cmfa")

PLAY_JS = r"""
() => {
  const videos = [...document.querySelectorAll('video')];
  const video = videos.sort(
    (a, b) => (b.videoWidth * b.videoHeight) - (a.videoWidth * a.videoHeight)
  )[0];
  const out = { videos: videos.length, hasVideo: Boolean(video), playing: false };
  if (!video) return out;
  window.__sniffVideo = video;
  try { video.muted = true; } catch (e) {}
  try {
    const promise = video.play();
    if (promise && promise.then) promise.then(() => {}, () => {});
  } catch (e) {}
  out.playing = !video.paused;
  let clicked = 0;
  const nodes = document.querySelectorAll(
    'button, [role="button"], .vjs-big-play-button, .play-button, ' +
    '.ytp-large-play-button, [aria-label*="lay"], [title*="lay"]'
  );
  for (const node of nodes) {
    if (clicked >= 25) break;
    try { node.click(); clicked += 1; } catch (e) {}
  }
  return out;
}
"""

RESUME_JS = r"""
() => {
  const video = window.__sniffVideo || document.querySelector('video');
  if (!video) return { hasVideo: false };
  try {
    if (video.paused) {
      const promise = video.play();
      if (promise && promise.then) promise.then(() => {}, () => {});
    }
  } catch (e) {}
  return {
    hasVideo: true,
    playing: !video.paused,
    time: video.currentTime,
    duration: Number.isFinite(video.duration) ? video.duration : null,
    src: video.currentSrc || video.src || '',
  };
}
"""


@dataclass
class SniffResult:
    url: str
    manifests: list[str] = field(default_factory=list)
    directs: list[str] = field(default_factory=list)
    title: str = ""
    has_video: bool = False
    blob_video: bool = False
    duration_hint: float | None = None
    headers_by_source: dict[str, dict[str, str]] = field(default_factory=dict)
    cookies: str = ""

    def headers_for(self, source: str) -> dict[str, str]:
        """ffmpeg/yt-dlp uchun so'rov sarlavhalari."""
        parsed = urlparse(self.url)
        headers: dict[str, str] = {
            "User-Agent": USER_AGENT,
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": self.url,
            "Origin": f"{parsed.scheme}://{parsed.netloc}",
        }
        if self.cookies:
            headers["Cookie"] = self.cookies
        for key, value in self.headers_by_source.get(source, {}).items():
            if value and key.lower() in {"authorization", "x-api-key", "x-playback-token", "x-auth-token"}:
                headers[key] = value
        return headers


def _request_headers(request) -> dict[str, str]:
    try:
        return dict(request.headers or {})
    except Exception:  # pragma: no cover
        return {}


def _cookie_string(cookies: list[dict], host: str) -> str:
    pairs: list[str] = []
    for cookie in cookies:
        domain = (cookie.get("domain") or "").lstrip(".").lower()
        if domain and not (host == domain or host.endswith("." + domain)):
            continue
        name = cookie.get("name")
        value = cookie.get("value")
        if name:
            pairs.append(f"{name}={value or ''}")
    return "; ".join(pairs)


async def sniff(url: str, timeout_s: int, job=None) -> SniffResult:
    try:
        from playwright.async_api import async_playwright
    except ImportError as exc:  # pragma: no cover
        raise DownloadError("playwright o'rnatilmagan.") from exc

    result = SniffResult(url=url)
    manifest_headers: dict[str, dict[str, str]] = {}
    state = {"segments": 0}
    loop = asyncio.get_running_loop()
    started = loop.time()

    def add_manifest(value: str, headers: dict[str, str] | None = None) -> None:
        if value not in result.manifests:
            result.manifests.append(value)
        if headers:
            manifest_headers[value] = {
                key: val for key, val in headers.items() if key and val
            }

    def on_request(request) -> None:
        value = request.url
        if value.startswith(("blob:", "data:", "about:")):
            return
        path = urlparse(value).path.lower()
        if path.endswith(MANIFEST_SUFFIXES):
            add_manifest(value, _request_headers(request))
        elif path.endswith(DIRECT_SUFFIXES):
            if value not in result.directs:
                result.directs.append(value)
        elif path.endswith(SEGMENT_SUFFIXES):
            state["segments"] += 1

    def on_response(response) -> None:
        value = response.url
        try:
            headers = response.headers or {}
        except Exception:  # pragma: no cover
            headers = {}
        content_type = (headers.get("content-type") or "").lower()
        if "mpegurl" in content_type or "dash+xml" in content_type:
            request = getattr(response, "request", None)
            add_manifest(value, _request_headers(request) if request else None)
        elif content_type.startswith(("video/", "audio/")):
            path = urlparse(value).path.lower()
            if path.endswith(DIRECT_SUFFIXES) and value not in result.directs:
                result.directs.append(value)

    async with async_playwright() as pw:
        try:
            browser = await pw.chromium.launch(
                headless=True,
                args=[
                    "--autoplay-policy=no-user-gesture-required",
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                ],
            )
        except Exception as exc:
            raise DownloadError(
                "Chromium ishga tushmadi. `python -m playwright install chromium` "
                f"buyrug'ini bajaring. ({exc})"
            ) from exc
        try:
            context = await browser.new_context(
                user_agent=USER_AGENT,
                locale="en-US",
                viewport={"width": 1366, "height": 768},
                ignore_https_errors=True,
                extra_http_headers={"Accept-Language": "en-US,en;q=0.9"},
            )
            page = await context.new_page()
            page.on("request", on_request)
            page.on("response", on_response)

            try:
                await page.goto(
                    url,
                    wait_until="domcontentloaded",
                    timeout=int(timeout_s * 1000),
                )
            except Exception as exc:
                raise DownloadError(
                    f"Sahifa ochilmadi ({type(exc).__name__}): {exc}"
                ) from exc
            with contextlib.suppress(Exception):
                await page.evaluate(PLAY_JS)

            deadline = started + timeout_s
            while loop.time() < deadline:
                await asyncio.sleep(2.0)
                try:
                    info = await page.evaluate(RESUME_JS)
                except Exception:
                    info = {}
                if info:
                    result.has_video = bool(info.get("hasVideo"))
                    if info.get("duration"):
                        result.duration_hint = float(info["duration"])
                    src = info.get("src") or ""
                    if src.startswith("blob:"):
                        result.blob_video = True
                if job is not None:
                    job.update(
                        stage=None,
                        percent=None,
                        detail=f"Kutilmoqda: {int(loop.time() - started)}s · "
                        f"{len(result.manifests)} oqim",
                    )
                if result.manifests and state["segments"] >= 3:
                    if loop.time() - started > 10:
                        break
                if not result.manifests and result.directs and state["segments"] == 0:
                    if loop.time() - started > 12:
                        break

            with contextlib.suppress(Exception):
                more = await page.evaluate(
                    "() => { const v = document.querySelector('video');"
                    " return v ? (v.currentSrc || v.src || '') : ''; }"
                )
                if isinstance(more, str) and more.startswith("blob:"):
                    result.blob_video = True
            with contextlib.suppress(Exception):
                result.title = (await page.title()).strip()
            with contextlib.suppress(Exception):
                host = urlparse(url).hostname or ""
                result.cookies = _cookie_string(await context.cookies(), host)
            result.headers_by_source = manifest_headers
            log.info(
                "sniff: manifests=%s directs=%s blob=%s title=%r",
                len(result.manifests),
                len(result.directs),
                result.blob_video,
                result.title,
            )
        finally:
            with contextlib.suppress(Exception):
                await browser.close()

    return result
