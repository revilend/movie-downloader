"""Telegram bot: havola yuboriladi -> bot videoni yuklab/yoqib, faylni qaytaradi."""

from __future__ import annotations

import asyncio
import contextlib
import html
import logging
import shutil
import time
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.types import FSInputFile, LinkPreviewOptions, Message

from .config import Config
from .ffmpeg import probe_duration, split_video
from .health import start_health_server
from .pipeline import fetch
from .progress import Job
from .utils import (
    Cancelled,
    DownloadError,
    UserError,
    extract_url,
    human_duration,
    human_size,
    normalize_url,
    progress_bar,
    safe_name,
)

log = logging.getLogger(__name__)

START_TEXT = """👋 <b>Salom!</b>

Menga sahifadagi video havolasini tashlang — men uni yuklab/yoqib, tayyor
faylni shu yerga qaytaraman.

<b>Qanday ishlaydi</b>
1. To'g'ridan-to'g'ri yuklab olish (yt-dlp) — eng tez yo'l.
2. Sayt oqimini ushlab, ffmpeg bilan yuklash (HLS/DASH, asl sifat).
3. Oxirgi chora: serverda real vaqtda yozib olish (qayta kodlanadi).

<b>Muhim</b>
• Yozib olish <b>serverda</b> ketadi, telefoningizda emas — shuning uchun
  qo'ng'iroq/xabarlar yozuvni to'xtatmaydi va telefonga hech narsa kelmaydi.
• Video uzunligi va yuklash chegarasi <code>.env</code> da sozlanadi.
• DRM bilan himoyalangan (Widevine/PlayReady) videolar yozilmaydi.
• Faqat o'zingizga tegishli yoki sayt ruxsat bergan kontentni yuklang.

Buyruqlar: /help · /cancel

Havolani yuboring 👇"""

HELP_TEXT = """ℹ️ <b>Yordam</b>

1. Sahifadagi (film/video) havolasini yuboring.
2. Bot navbatga qo'yadi va holatni yangilab boradi.
3. Tayyor bo'lsa videoni shu chatga yuboradi.

/cancel — joriy vazifani bekor qiladi.

Yuklash chegarasi: bot odatda 50 MB gacha yuboradi. Kattaroq fayl uchun
lokal Bot API server ishlatiladi (README ga qarang)."""


def render_status(job: Job) -> str:
    lines = [f"<b>{html.escape(job.stage)}</b>"]
    if job.percent is not None:
        lines.append(
            f"{progress_bar(job.percent)} <b>{job.percent:.0f}%</b>"
        )
    if job.detail:
        lines.append(f"<code>{html.escape(job.detail)}</code>")
    return "\n".join(lines)


async def safe_edit(message: Message, text: str) -> None:
    with contextlib.suppress(TelegramAPIError):
        await message.edit_text(
            text, link_preview_options=LinkPreviewOptions(is_disabled=True)
        )


def build_dispatcher(cfg: Config) -> Dispatcher:
    dp = Dispatcher()
    semaphore = asyncio.Semaphore(cfg.max_concurrent)
    jobs: dict[int, Job] = {}
    tasks: dict[int, asyncio.Task] = {}

    def allowed(message: Message) -> bool:
        if not cfg.allowed_users:
            return True
        user = message.from_user
        return bool(user and user.id in cfg.allowed_users)

    async def report(status: Message, job: Job, stop: asyncio.Event) -> None:
        last = ""
        while not stop.is_set():
            text = render_status(job)
            if text != last:
                await safe_edit(status, text)
                last = text
            try:
                await asyncio.wait_for(stop.wait(), timeout=2.5)
            except asyncio.TimeoutError:
                pass

    async def run_job(message: Message, status: Message, url: str, job: Job) -> None:
        user_id = message.from_user.id if message.from_user else 0
        work_dir = cfg.work_dir / f"{user_id}-{int(time.time())}"
        stop = asyncio.Event()
        reporter = asyncio.create_task(report(status, job, stop))
        try:
            async with semaphore:
                if job.cancelled:
                    raise Cancelled()
                await safe_edit(status, render_status(job))
                work_dir.mkdir(parents=True, exist_ok=True)
                async with asyncio.timeout(cfg.job_timeout_s):
                    result = await fetch(
                        url, work_dir, cfg, job, lambda: job.cancelled
                    )
                if job.cancelled:
                    raise Cancelled()

                size = result.path.stat().st_size
                limit = cfg.max_upload_mb * 1024 * 1024
                title = safe_name(result.title, fallback="video")

                async def send_file(
                    path: Path, caption: str, seconds: float | None
                ) -> None:
                    suffix = path.suffix.lower() or ".mp4"
                    if suffix == ".mp4":
                        try:
                            await message.answer_video(
                                FSInputFile(path, filename=f"{title}{suffix}"),
                                caption=caption,
                                duration=int(seconds or 0) or None,
                                supports_streaming=True,
                            )
                            return
                        except TelegramBadRequest as exc:
                            log.warning("video sifatida yuborilmadi: %s", exc)
                    await message.answer_document(
                        FSInputFile(path, filename=f"{title}{suffix}"),
                        caption=caption,
                    )

                if size <= limit:
                    await safe_edit(status, "📤 Telegramga yuborilyapti…")
                    caption = (
                        f"🎬 {html.escape(title)}\n"
                        f"⏱ {human_duration(result.duration)} · "
                        f"{human_size(size)} · {result.method}"
                    )
                    await send_file(result.path, caption, result.duration)
                    await safe_edit(status, "✅ Tayyor — video yuborildi.")
                    return

                if not cfg.split_large_files:
                    await safe_edit(
                        status,
                        "⚠️ Fayl juda katta: "
                        f"<code>{human_size(size)}</code>, limit "
                        f"<code>{human_size(limit)}</code>.\n\n"
                        "`SPLIT_LARGE_FILES=1` qilib qayta yoqing yoki lokal "
                        "Bot API server ishlatib, `MAX_UPLOAD_MB` ni oshiring.",
                    )
                    return

                target = int(limit * 0.95)
                await safe_edit(
                    status,
                    "✂️ Fayl "
                    f"<code>{human_size(size)}</code> — Telegram limiti "
                    f"<code>{human_size(limit)}</code>. "
                    f"Har biri ~<code>{human_size(target)}</code> bo'lgan "
                    "bo'laklarga bo'linadi…",
                )
                try:
                    parts = await split_video(
                        result.path, work_dir / "parts", max_bytes=target, progress=job
                    )
                    if parts and parts[0] != result.path:
                        # bo'laklar tayyor — asl faylni o'chirib joy bo'shatamiz
                        result.path.unlink(missing_ok=True)
                except DownloadError as exc:
                    await safe_edit(
                        status,
                        "❌ Bo'laklarga bo'lib bo'lmadi.\n\n"
                        f"<code>{html.escape(str(exc))}</code>",
                    )
                    return

                total_parts = len(parts)
                for index, part in enumerate(parts, start=1):
                    if job.cancelled:
                        raise Cancelled()
                    part_size = part.stat().st_size
                    part_seconds = await probe_duration(part)
                    await safe_edit(
                        status,
                        f"📤 Yuborilyapti: {index}/{total_parts} "
                        f"(<code>{human_size(part_size)}</code>)…",
                    )
                    caption = (
                        f"🎬 {html.escape(title)} — {index}/{total_parts}\n"
                        f"⏱ {human_duration(part_seconds)} · "
                        f"{human_size(part_size)} · {result.method}"
                    )
                    await send_file(part, caption, part_seconds)
                    await asyncio.sleep(0.6)
                await safe_edit(
                    status,
                    f"✅ Tayyor — {total_parts} bo'lak yuborildi. "
                    "Ularni istalgan pleyerda ketma-ket ko'rish mumkin.",
                )
        except Cancelled:
            await safe_edit(status, "🚫 Bekor qilindi.")
        except UserError as exc:
            await safe_edit(status, f"⚠️ {html.escape(str(exc))}")
        except DownloadError as exc:
            await safe_edit(status, f"❌ Yuklab bo'lmadi.\n\n<code>{html.escape(str(exc))}</code>")
        except TimeoutError:
            minutes = cfg.job_timeout_s // 60
            await safe_edit(
                status,
                f"❌ Vaqt tugadi ({minutes} daqiqa). "
                "`JOB_TIMEOUT_MINUTES` ni oshirib qayta urinib ko'ring.",
            )
        except Exception as exc:
            log.exception("kutilmagan xato")
            reason = f"{type(exc).__name__}: {exc}".strip()[:300]
            await safe_edit(
                status,
                "❌ Kutilmagan xato. Qayta urinib ko'ring.\n\n"
                f"<code>{html.escape(reason)}</code>",
            )
        finally:
            stop.set()
            with contextlib.suppress(Exception):
                await reporter
            jobs.pop(user_id, None)
            tasks.pop(user_id, None)
            shutil.rmtree(work_dir, ignore_errors=True)

    @dp.message(CommandStart())
    async def on_start(message: Message) -> None:
        await message.answer(START_TEXT)

    @dp.message(Command("help"))
    async def on_help(message: Message) -> None:
        await message.answer(HELP_TEXT)

    @dp.message(Command("cancel"))
    async def on_cancel(message: Message) -> None:
        user = message.from_user
        job = jobs.get(user.id) if user else None
        if job is None:
            await message.answer("Bekor qiladigan vazifa yo'q.")
            return
        job.cancelled = True
        await message.answer("🚫 Bekor qilish so'raldi…")

    async def handle_link(message: Message, link: str) -> None:
        if not allowed(message):
            await message.answer("⛔️ Sizga ruxsat berilmagan.")
            return
        user = message.from_user
        if user is None:
            return
        if user.id in tasks and not tasks[user.id].done():
            await message.answer(
                "⏳ Sizda allaqachon vazifa ketmoqda. Tugashini kuting yoki "
                "/cancel yuboring."
            )
            return
        try:
            url = normalize_url(link)
        except UserError as exc:
            await message.answer(f"⚠️ {exc}")
            return
        job = Job(stage="Navbatda…")
        jobs[user.id] = job
        nobr = url.replace("&", "&amp;").replace("<", "&lt;")
        status = await message.answer(
            f"⏳ Navbatga qo'yildi…\n<code>{nobr}</code>",
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )
        tasks[user.id] = asyncio.create_task(run_job(message, status, url, job))

    @dp.message(Command("dl"))
    async def on_dl(message: Message) -> None:
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) < 2 or not parts[1].strip():
            await message.answer("Ishlatish: <code>/dl https://sayt/video</code>")
            return
        await handle_link(message, extract_url(parts[1]))

    @dp.message(F.text & ~F.text.startswith("/"))
    async def on_text(message: Message) -> None:
        await handle_link(message, extract_url(message.text or ""))

    return dp


async def main() -> None:
    from dotenv import load_dotenv

    load_dotenv()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    cfg = Config.from_env()
    cfg.work_dir.mkdir(parents=True, exist_ok=True)

    session = None
    if cfg.api_base:
        session = AiohttpSession(api=TelegramAPIServer.from_base(cfg.api_base))
    bot = Bot(
        cfg.token,
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = build_dispatcher(cfg)
    if cfg.health_port:
        start_health_server(cfg.health_port)
    try:
        me = await bot.get_me()
        log.info("Bot ishga tushdi: @%s", me.username)
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(
            bot, allowed_updates=dp.resolve_used_update_types()
        )
    finally:
        await bot.session.close()


def run() -> None:
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
