"""/start, /help, /account and the sponsor-subscription recheck."""
from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.database.models import User
from bot.database.repositories import UserRepository
from bot.keyboards.inline import main_menu_keyboard, premium_keyboard
from bot.middlewares.subscription import build_join_keyboard, missing_channels

router = Router(name="start")

WELCOME = (
    "👋 <b>Welcome to Media Downloader!</b>\n\n"
    "Send me a link from <b>YouTube, Instagram, TikTok, Spotify, "
    "SoundCloud, Pinterest, Twitter/X</b> and I'll download it for you.\n\n"
    "Just paste a link to begin. 🚀"
)

HELP = (
    "<b>How to use</b>\n"
    "1. Copy a media link from a supported platform.\n"
    "2. Paste it here.\n"
    "3. Pick a quality and I'll send it back.\n\n"
    f"<b>Free tier:</b> {settings.free_daily_limit} downloads/day.\n"
    "<b>Premium:</b> unlimited, up to 1080p & 320kbps audio.\n\n"
    "Supported: YouTube, Instagram, TikTok, Spotify, SoundCloud, "
    "Pinterest, Twitter/X and 1000+ more."
)


async def _account_text(session: AsyncSession, user: User) -> str:
    repo = UserRepository(session)
    tier = await repo.effective_tier(user)
    allowed, remaining = await repo.can_download(user)
    if tier.value == "premium":
        quota = "♾️ Unlimited (Premium)"
    else:
        quota = f"{remaining}/{settings.free_daily_limit} left today"
    return (
        "📊 <b>Your Account</b>\n\n"
        f"🆔 ID: <code>{user.id}</code>\n"
        f"🎖 Tier: <b>{tier.value.title()}</b>\n"
        f"📥 Today: {quota}\n"
        f"📦 Total downloads: {user.total_downloads}"
    )


@router.message(CommandStart())
async def cmd_start(message: Message, bot: Bot, user: User) -> None:
    missing = await missing_channels(bot, user.id)
    if missing:
        kb = await build_join_keyboard(bot, missing)
        await message.answer(
            "🔒 To use this bot, please join our sponsor channel(s) first:",
            reply_markup=kb,
        )
        return
    is_premium = user.tier.value == "premium"
    await message.answer(WELCOME, reply_markup=main_menu_keyboard(is_premium))


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(HELP)


@router.message(Command("account"))
async def cmd_account(message: Message, session: AsyncSession, user: User) -> None:
    await message.answer(await _account_text(session, user))


@router.callback_query(F.data == "account")
async def cb_account(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    await call.message.edit_text(await _account_text(session, user))
    await call.answer()


@router.callback_query(F.data == "help")
async def cb_help(call: CallbackQuery) -> None:
    await call.message.edit_text(HELP)
    await call.answer()


@router.callback_query(F.data.in_({"premium", "buy:local"}))
async def cb_premium(call: CallbackQuery) -> None:
    text = (
        "⭐ <b>Upgrade to Premium</b>\n\n"
        f"• Unlimited downloads\n• Up to 1080p video & 320kbps audio\n"
        f"• Batch processing\n• Priority queue\n\n"
        f"Valid for {settings.premium_days} days. Choose a payment method:"
    )
    await call.message.edit_text(text, reply_markup=premium_keyboard())
    await call.answer()


@router.callback_query(F.data == "check_sub")
async def cb_check_sub(call: CallbackQuery, bot: Bot, user: User) -> None:
    missing = await missing_channels(bot, user.id)
    if missing:
        await call.answer("You haven't joined all channels yet.", show_alert=True)
        return
    is_premium = user.tier.value == "premium"
    await call.message.edit_text(WELCOME, reply_markup=main_menu_keyboard(is_premium))
    await call.answer("✅ Thanks for joining!")
