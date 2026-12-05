"""Oxirgi chora: brauzerdagi video elementini real vaqtda yozib olish.

`video.captureStream()` + `MediaRecorder` ishlatiladi: pleyer MSE orqali
o'ynatayotgan videoni qayta kodlab webm qilib yozib oladi. Bu faqat DRM
bilan himoyalanmagan oqimlarda ishlaydi va video davomiyligi qadar vaqt oladi.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import logging
from pathlib import Path

from .ffmpeg import probe_duration, remux_webm, stream_duration
from .sniffer import USER_AGENT
from .utils import DownloadError

log = logging.getLogger(__name__)

CAPTURE_START_JS = r"""
async () => {
  const videos = [...document.querySelectorAll('video')];
  const video = videos.sort(
    (a, b) => (b.videoWidth * b.videoHeight) - (a.videoWidth * a.videoHeight)
  )[0];
  if (!video) return { ok: false, reason: 'no-video' };
  window.__recVideo = video;
  try { video.muted = false; video.volume = 1.0; } catch (e) {}
  try {
    const promise = video.play();
    if (promise && promise.then) await promise;
  } catch (e) {}
  if (!(video.captureStream || video.mozCaptureStream)) {
    return { ok: false, reason: 'no-capture' };
  }
  const stream = (video.captureStream || video.mozCaptureStream).call(video);
  const kinds = [
    'video/webm;codecs=vp9,opus',
    'video/webm;codecs=vp8,opus',
    'video/webm;codecs=vp9',
    'video/webm;codecs=vp8',
    'video/webm',
  ];
  const mime = kinds.find(
    (kind) => window.MediaRecorder && MediaRecorder.isTypeSupported(kind)
  );
  if (!mime) return { ok: false, reason: 'no-mime' };
  const recorder = new MediaRecorder(stream, {
    mimeType: mime,
    videoBitsPerSecond: 4000000,
    audioBitsPerSecond: 128000,
  });
  recorder.ondataavailable = async (event) => {
    if (!event.data || !event.data.size) return;
    try {
      const bytes = new Uint8Array(await event.data.arrayBuffer());
      let binary = '';
      for (let i = 0; i < bytes.length; i += 0x8000) {
        binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
      }
      window.__recSink(btoa(binary));
    } catch (e) {}
  };
  recorder.start(1000);
  window.__rec = recorder;
  return {
    ok: true,
    mime,
    hasAudio: stream.getAudioTracks().length > 0,
    width: video.videoWidth,
    height: video.videoHeight,
    duration: Number.isFinite(video.duration) ? video.duration : null,
  };
}
"""

CAPTURE_POLL_JS = r"""
() => {
  const video = window.__recVideo || document.querySelector('video');
  const recorder = window.__rec;
  return {
    state: recorder ? recorder.state : 'none',
    time: video ? video.currentTime : 0,
    duration: video && Number.isFinite(video.duration) ? video.duration : null,
    ended: video ? video.ended : true,
    paused: video ? video.paused : true,
  };
}
"""

CAPTURE_RESUME_JS = r"""
() => {
  const video = window.__recVideo || document.querySelector('video');
  if (video && video.paused) {
    try {
      const promise = video.play();
      if (promise && promise.then) promise.then(() => {}, () => {});
    } catch (e) {}
  }
  return true;
}
"""

CAPTURE_STOP_JS = r"""
() => {
  const recorder = window.__rec;
  if (recorder && recorder.state !== 'inactive') recorder.stop();
  return true;
}
"""


async def record_page(
    url: str,
    out: Path,
    *,
    max_seconds: int,
    job=None,
    cancelled=None,
    wait_s: float = 45.0,
) -> tuple[Path, float | None] | None:
    """Videoni real vaqtda yozib oladi: (fayl, davomiylik) yoki None."""
    from playwright.async_api import async_playwright

    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(
                headless=True,
                args=[
                    "--autoplay-policy=no-user-gesture-required",
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                ],
            )
            try:
                context = await browser.new_context(
                    user_agent=USER_AGENT,
                    locale="en-US",
                    viewport={"width": 1366, "height": 768},
                    ignore_https_errors=True,
                )
                handle = out.open("wb")

                def sink(source, payload: str) -> None:
                    try:
                        handle.write(base64.b64decode(payload))
                    except Exception:  # pragma: no cover
                        log.warning("yozuv bo'lagi saqlanmadi")

                await context.expose_binding("__recSink", sink)
                page = await context.new_page()
                await page.goto(
                    url, wait_until="domcontentloaded", timeout=int(wait_s * 1000)
                )

                loop = asyncio.get_running_loop()
                deadline = loop.time() + wait_s
                started = None
                info: dict = {}
                while loop.time() < deadline:
                    if cancelled is not None and cancelled():
                        break
                    try:
                        info = await page.evaluate(CAPTURE_START_JS)
                    except Exception as exc:
                        log.info("yozuvni boshlash urinishi xato: %s", exc)
                        info = {}
                    if info and info.get("ok"):
                        started = loop.time()
                        break
                    await asyncio.sleep(3)
                    if job is not None:
                        job.update(
                            detail=f"Video topilishini kutish: "
                            f"{int(max(0, deadline - loop.time()))}s"
                        )

                if not started:
                    log.info("yozib olish boshlanmadi: %s", info.get("reason"))
                    with contextlib.suppress(Exception):
                        await context.close()
                    handle.close()
                    out.unlink(missing_ok=True)
                    return None

                if info.get("hasAudio") is False:
                    log.warning("ovoz yo'q: faqat video yoziladi")

                total = info.get("duration") or None
                max_end = started + max_seconds
                while loop.time() < max_end:
                    if cancelled is not None and cancelled():
                        break
                    await asyncio.sleep(2)
                    with contextlib.suppress(Exception):
                        await page.evaluate(CAPTURE_RESUME_JS)
                    try:
                        poll = await page.evaluate(CAPTURE_POLL_JS)
                    except Exception:
                        break
                    time_now = float(poll.get("time") or 0)
                    duration = poll.get("duration") or total
                    if job is not None:
                        if duration:
                            percent = min(99.0, 100.0 * time_now / float(duration))
                            job.update(
                                percent=percent,
                                detail=f"Yozilmoqda: {int(time_now)}s / {int(float(duration))}s",
                            )
                        else:
                            job.update(detail=f"Yozilmoqda: {int(time_now)}s")
                    if poll.get("ended"):
                        break
                    if duration and time_now >= float(duration) - 0.6:
                        break
                    if poll.get("state") == "inactive":
                        break

                with contextlib.suppress(Exception):
                    await page.evaluate(CAPTURE_STOP_JS)
                await asyncio.sleep(2)
                with contextlib.suppress(Exception):
                    await context.close()
                handle.close()
            finally:
                with contextlib.suppress(Exception):
                    await browser.close()
    except DownloadError:
        raise
    except Exception as exc:  # pragma: no cover
        log.warning("yozib olishda xato: %s", exc)
        out.unlink(missing_ok=True)
        return None

    if not out.exists() or out.stat().st_size < 20_000:
        out.unlink(missing_ok=True)
        return None
    log.info("yozib olindi: %s (%s bayt)", out, out.stat().st_size)

    # MediaRecorder faylida Duration bo'lmaydi: qayta muxlab tuzatamiz
    fixed = await remux_webm(out, out.with_name(out.stem + "-fixed.webm"))
    if fixed is not None:
        out.unlink(missing_ok=True)
        fixed.rename(out)
    duration = await probe_duration(out)
    if duration is None:
        duration = await stream_duration(out)
    return out, duration
