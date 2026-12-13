"""Core media-download workflow: URL in -> quality menu -> upload out."""
from __future__ import annotations

import asyncio
import time
import uuid

from aiogram import Bot, F, Router
from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    FSInputFile,
    Message,
)
from sqlalchemy.ext.asyncio import AsyncSession

from bot.cache.redis_client import redis_cache
from bot.database.models import MediaType, User
from bot.database.repositories import (
    CacheRepository,
    DownloadRepository,
    UserRepository,
)
from bot.keyboards.inline import premium_keyboard, quality_keyboard
from bot.middlewares.subscription import build_join_keyboard, missing_channels
from bot.services.downloader import (
    DownloadException,
    DownloadResult,
    cleanup,
    downloader,
    option_from_key,
)
from bot.services.platforms import detect_platform
from bot.utils.helpers import extract_first_url, progress_bar, url_hash
from bot.utils.logging import get_logger

router = Router(name="download")
log = get_logger("handler.download")

TOKEN_TTL = 1800  # pending-request lifetime in Redis


def _premium_max_height(is_premium: bool) -> int:
    return 1080 if is_premium else 720


# ---------------- Step 1: receive a URL ----------------
@router.message(F.text.regexp(r"https?://"))
async def on_url(
    message: Message, bot: Bot, session: AsyncSession, user: User
) -> None:
    url = extract_first_url(message.text or "")
    if not url:
        return

    # Sponsor gate
    missing = await missing_channels(bot, user.id)
    if missing:
        kb = await build_join_keyboard(bot, missing)
        await message.answer(
            "🔒 Please join our sponsor channel(s) to use the bot:", reply_markup=kb
        )
        return

    # Quota check
    repo = UserRepository(session)
    allowed, remaining = await repo.can_download(user)
    if not allowed:
        await message.answer(
            "📉 You've hit your <b>free daily limit</b>.\n"
            "Upgrade to Premium for unlimited downloads:",
            reply_markup=premium_keyboard(),
        )
        return

    is_premium = (await repo.effective_tier(user)).value == "premium"
    status = await message.answer("🔎 Analyzing link…")

    try:
        info = await downloader.probe(url, max_height=_premium_max_height(is_premium))
    except DownloadException as exc:
        await status.edit_text(f"⚠️ {exc.message}")
        return
    except Exception as exc:  # noqa: BLE001
        log.error("probe_error", url=url, error=str(exc))
        await status.edit_text("⚠️ Could not read that link.")
        return

    if not info.options:
        await status.edit_text("⚠️ No downloadable media found at that link.")
        return

    # Stash the URL under a short token so callback_data stays tiny.
    token = uuid.uuid4().hex[:16]
    await redis_cache.client.set(f"req:{token}", url, ex=TOKEN_TTL)

    header = f"🎬 <b>{info.title[:120]}</b>\n"
    if info.uploader:
        header += f"👤 {info.uploader}\n"
    header += "\nChoose a format:"
    await status.edit_text(header, reply_markup=quality_keyboard(token, info.options))


# ---------------- Step 2: quality chosen ----------------
@router.callback_query(F.data.startswith("cancel:"))
async def on_cancel(call: CallbackQuery) -> None:
    token = call.data.split(":", 1)[1]
    await redis_cache.client.delete(f"req:{token}")
    await call.message.edit_text("❌ Cancelled.")
    await call.answer()


@router.callback_query(F.data.startswith("dl:"))
async def on_quality(
    call: CallbackQuery, bot: Bot, session: AsyncSession, user: User
) -> None:
    try:
        _, token, key = call.data.split(":", 2)
    except ValueError:
        await call.answer("Invalid selection.", show_alert=True)
        return

    url = await redis_cache.client.get(f"req:{token}")
    if not url:
        await call.answer("This request expired. Please resend the link.", show_alert=True)
        await call.message.edit_text("⌛ Request expired. Please send the link again.")
        return

    option = option_from_key(key)
    if option is None:
        await call.answer("Unknown format.", show_alert=True)
        return

    repo = UserRepository(session)
    allowed, _ = await repo.can_download(user)
    if not allowed:
        await call.answer("Daily limit reached.", show_alert=True)
        await call.message.edit_text(
            "📉 Free daily limit reached. Upgrade for unlimited:",
            reply_markup=premium_keyboard(),
        )
        return

    await call.answer()
    platform = detect_platform(url)
    uh = url_hash(url)
    quality = option.key

    # ---- Fast path: cached Telegram file_id (Redis -> Postgres) ----
    served = await _try_serve_cached(
        bot, call, session, user, url, uh, option.media_type, quality, platform
    )
    if served:
        await redis_cache.client.delete(f"req:{token}")
        return

    # ---- Dedup concurrent identical downloads ----
    lock_name = f"{uh}:{quality}"
    if not await redis_cache.acquire_lock(lock_name, ttl=300):
        await call.message.edit_text("⏳ This is already being processed. Please wait…")
        return

    await call.message.edit_text(f"⬇️ Starting…\n{progress_bar(0)} 0%")
    result: DownloadResult | None = None
    try:
        result = await _run_download(bot, call, url, option)
        await _upload_and_cache(
            bot, call, session, user, url, uh, quality, platform, result
        )
        await redis_cache.client.delete(f"req:{token}")
    except DownloadException as exc:
        await _log_failure(session, user, platform, url, option.media_type)
        if exc.too_large:
            await call.message.edit_text(
                f"📦 {exc.message}\n\nPremium raises limits & quality:",
                reply_markup=premium_keyboard(),
            )
        else:
            await call.message.edit_text(f"⚠️ {exc.message}")
    except Exception as exc:  # noqa: BLE001
        log.error("download_handler_error", url=url, error=str(exc))
        await _log_failure(session, user, platform, url, option.media_type)
        await call.message.edit_text("⚠️ Something went wrong. Please try again.")
    finally:
        await redis_cache.release_lock(lock_name)
        if result is not None:
            cleanup(result)


# ---------------- helpers ----------------
async def _try_serve_cached(
    bot: Bot,
    call: CallbackQuery,
    session: AsyncSession,
    user: User,
    url: str,
    uh: str,
    media_type: MediaType,
    quality: str,
    platform: str | object,
) -> bool:
    mt = media_type.value
    file_id = await redis_cache.get_file_id(uh, mt, quality)

    cache_repo = CacheRepository(session)
    title = None
    size = 0
    if file_id is None:
        hit = await cache_repo.find(uh, media_type, quality)
        if hit is not None:
            file_id = hit.file_id
            title = hit.title
            size = hit.file_size
            await redis_cache.set_file_id(uh, mt, quality, file_id)

    if file_id is None:
        return False

    try:
        await _send_file_id(bot, call.message.chat.id, media_type, file_id, title)
    except TelegramBadRequest:
        # file_id went stale (e.g. older than 48h or wrong type) — fall back.
        return False

    await call.message.delete()
    repo = UserRepository(session)
    await repo.increment_usage(user)
    await DownloadRepository(session).log(
        user.id,
        platform=str(getattr(platform, "value", platform)),
        url=url,
        media_type=media_type,
        file_size=size,
        from_cache=True,
        success=True,
    )
    return True


async def _run_download(
    bot: Bot, call: CallbackQuery, url: str, option
) -> DownloadResult:
    last_edit = {"t": 0.0}

    # progress_cb is invoked on the event loop thread (downloader marshals it
    # there via call_soon_threadsafe), so create_task is safe here.
    def progress_cb(percent: float, label: str) -> None:
        now = time.monotonic()
        if now - last_edit["t"] < 2.0 and percent < 100:
            return
        last_edit["t"] = now
        text = f"{label}…\n{progress_bar(percent)} {percent:.0f}%"
        asyncio.create_task(_safe_edit(call.message, text))

    await bot.send_chat_action(
        call.message.chat.id,
        ChatAction.UPLOAD_VIDEO
        if option.media_type == MediaType.VIDEO
        else ChatAction.UPLOAD_DOCUMENT,
    )
    return await downloader.download(url, option, progress_cb=progress_cb)


async def _upload_and_cache(
    bot: Bot,
    call: CallbackQuery,
    session: AsyncSession,
    user: User,
    url: str,
    uh: str,
    quality: str,
    platform,
    result: DownloadResult,
) -> None:
    await _safe_edit(call.message, "📤 Uploading to Telegram…")

    thumb = (
        FSInputFile(str(result.thumbnail_path))
        if result.thumbnail_path and result.thumbnail_path.exists()
        else None
    )
    media = FSInputFile(str(result.path))
    caption = f"✅ <b>{result.title[:200]}</b>"

    if result.media_type == MediaType.VOICE:
        sent = await bot.send_voice(
            call.message.chat.id,
            media,
            duration=result.duration or 0,
            caption=caption,
        )
        file_id = sent.voice.file_id
    elif result.media_type == MediaType.AUDIO:
        sent = await bot.send_audio(
            call.message.chat.id,
            media,
            title=result.title[:64],
            performer=(result.artist or "")[:64],
            duration=result.duration or 0,
            thumbnail=thumb,
            caption=caption,
        )
        file_id = sent.audio.file_id
    else:
        sent = await bot.send_video(
            call.message.chat.id,
            media,
            caption=caption,
            duration=result.duration or 0,
            width=result.width or 0,
            height=result.height or 0,
            thumbnail=thumb,
            supports_streaming=True,
        )
        file_id = sent.video.file_id

    try:
        await call.message.delete()
    except TelegramBadRequest:
        pass

    # Persist caches
    mt = result.media_type.value
    await redis_cache.set_file_id(uh, mt, quality, file_id)
    await CacheRepository(session).store(
        url_hash=uh,
        source_url=url,
        platform=str(getattr(platform, "value", platform)),
        media_type=result.media_type,
        quality=quality,
        file_id=file_id,
        title=result.title,
        file_size=result.file_size,
    )

    # Usage + log
    repo = UserRepository(session)
    await repo.increment_usage(user)
    await DownloadRepository(session).log(
        user.id,
        platform=str(getattr(platform, "value", platform)),
        url=url,
        media_type=result.media_type,
        file_size=result.file_size,
        from_cache=False,
        success=True,
    )


async def _send_file_id(
    bot: Bot, chat_id: int, media_type: MediaType, file_id: str, title: str | None
) -> None:
    caption = f"✅ <b>{title[:200]}</b>" if title else None
    if media_type == MediaType.VOICE:
        await bot.send_voice(chat_id, file_id, caption=caption)
    elif media_type == MediaType.AUDIO:
        await bot.send_audio(chat_id, file_id, caption=caption)
    elif media_type == MediaType.PHOTO:
        await bot.send_photo(chat_id, file_id, caption=caption)
    else:
        await bot.send_video(chat_id, file_id, caption=caption, supports_streaming=True)


async def _safe_edit(message: Message, text: str) -> None:
    try:
        await message.edit_text(text)
    except TelegramBadRequest:
        pass


async def _log_failure(
    session: AsyncSession, user: User, platform, url: str, media_type: MediaType
) -> None:
    await DownloadRepository(session).log(
        user.id,
        platform=str(getattr(platform, "value", platform)),
        url=url,
        media_type=media_type,
        from_cache=False,
        success=False,
    )


# A user sent a voice / audio / video / photo instead of a link.
@router.message(F.voice | F.audio | F.video | F.video_note | F.photo | F.document)
async def on_media_message(message: Message) -> None:
    await message.answer(
        "🎙 I download media from <b>links</b>, not uploaded files.\n"
        "Paste a URL from YouTube, Instagram, TikTok, Spotify, SoundCloud, "
        "Pinterest or Twitter/X, then pick <b>🎙 Voice note</b> if you want a "
        "voice message back."
    )


# Fallback: plain text that isn't a URL and isn't a command.
@router.message(F.text & ~F.text.startswith("/"))
async def on_non_url(message: Message) -> None:
    await message.answer(
        "🤔 Send me a valid media link (YouTube, Instagram, TikTok, Spotify…)."
    )
