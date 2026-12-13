"""Forced sponsor-channel membership gate.

Used as a reusable check (not a global middleware) so commands like /start can
show the join prompt, while admins bypass it entirely.
"""
from __future__ import annotations

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)

from bot.config import settings
from bot.utils.logging import get_logger

log = get_logger("mw.subscription")

_MEMBER_STATUSES = {"member", "administrator", "creator"}


async def missing_channels(bot: Bot, user_id: int) -> list[str]:
    """Return sponsor channels the user has NOT joined."""
    if not settings.sponsor_channels or settings.is_admin(user_id):
        return []

    missing: list[str] = []
    for channel in settings.sponsor_channels:
        chat_id = channel if channel.startswith("-100") else channel
        try:
            member = await bot.get_chat_member(chat_id, user_id)
            if member.status not in _MEMBER_STATUSES:
                missing.append(channel)
        except TelegramBadRequest as exc:
            # Bot likely not an admin of the channel — skip rather than block.
            log.warning("sponsor_check_failed", channel=channel, error=str(exc))
            continue
    return missing


async def build_join_keyboard(bot: Bot, channels: list[str]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for ch in channels:
        url = None
        title = ch
        try:
            chat = await bot.get_chat(ch)
            title = chat.title or ch
            if chat.username:
                url = f"https://t.me/{chat.username}"
            else:
                invite = await bot.create_chat_invite_link(chat.id)
                url = invite.invite_link
        except TelegramBadRequest:
            if ch.startswith("@"):
                url = f"https://t.me/{ch.lstrip('@')}"
        if url:
            rows.append([InlineKeyboardButton(text=f"📢 Join {title}", url=url)])
    rows.append(
        [InlineKeyboardButton(text="✅ I've Joined", callback_data="check_sub")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)
