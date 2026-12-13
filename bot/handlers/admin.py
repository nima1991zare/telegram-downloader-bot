"""Admin control panel: /stats, /broadcast, /ban, /unban, /grant_premium, /revoke_premium."""
from __future__ import annotations

import asyncio

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandObject
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.database.repositories import StatsRepository, UserRepository
from bot.utils.helpers import human_size
from bot.utils.logging import get_logger

router = Router(name="admin")
log = get_logger("handler.admin")

# Restrict every handler in this router to admins only.
router.message.filter(F.from_user.id.in_(set(settings.admin_ids)))


@router.message(Command("stats"))
async def cmd_stats(message: Message, session: AsyncSession) -> None:
    stats = await StatsRepository(session).overview()
    await message.answer(
        "📊 <b>Bot Statistics</b>\n\n"
        f"👥 Total users: <b>{stats['total_users']}</b>\n"
        f"⭐ Premium users: <b>{stats['premium_users']}</b>\n"
        f"🟢 Active (24h): <b>{stats['dau']}</b>\n"
        f"📦 Total downloads: <b>{stats['total_downloads']}</b>\n"
        f"⚡ Cache hits: <b>{stats['cache_hits']}</b>\n"
        f"💾 Bandwidth saved: <b>{human_size(stats['bandwidth_saved'])}</b>"
    )


@router.message(Command("broadcast"))
async def cmd_broadcast(
    message: Message, command: CommandObject, bot: Bot, session: AsyncSession
) -> None:
    """Reply to any message with /broadcast to forward it to everyone,
    or use `/broadcast <text>` to send plain text."""
    reply = message.reply_to_message
    text = command.args

    if reply is None and not text:
        await message.answer(
            "Usage:\n"
            "• <code>/broadcast your message</code>\n"
            "• or reply to a message (text/photo/video) with <code>/broadcast</code>"
        )
        return

    user_ids = await UserRepository(session).all_active_ids()
    status = await message.answer(f"📣 Broadcasting to {len(user_ids)} users…")

    sent = failed = 0
    for uid in user_ids:
        try:
            if reply is not None:
                await reply.copy_to(uid)
            else:
                await bot.send_message(uid, text)  # type: ignore[arg-type]
            sent += 1
        except TelegramRetryAfter as exc:
            await asyncio.sleep(exc.retry_after)
            try:
                if reply is not None:
                    await reply.copy_to(uid)
                else:
                    await bot.send_message(uid, text)  # type: ignore[arg-type]
                sent += 1
            except Exception:  # noqa: BLE001
                failed += 1
        except TelegramForbiddenError:
            failed += 1  # user blocked the bot
        except Exception as exc:  # noqa: BLE001
            failed += 1
            log.warning("broadcast_error", uid=uid, error=str(exc))
        # ~25 msg/s stays under Telegram's global broadcast limit.
        await asyncio.sleep(0.04)

    await status.edit_text(
        f"✅ Broadcast finished.\nDelivered: <b>{sent}</b>\nFailed: <b>{failed}</b>"
    )


def _parse_target(command: CommandObject, message: Message) -> int | None:
    if command.args:
        try:
            return int(command.args.split()[0])
        except ValueError:
            return None
    if message.reply_to_message and message.reply_to_message.from_user:
        return message.reply_to_message.from_user.id
    return None


@router.message(Command("ban"))
async def cmd_ban(
    message: Message, command: CommandObject, session: AsyncSession
) -> None:
    target = _parse_target(command, message)
    if target is None:
        await message.answer("Usage: <code>/ban &lt;user_id&gt;</code>")
        return
    ok = await UserRepository(session).set_banned(target, True)
    await message.answer(
        f"🚫 User <code>{target}</code> banned." if ok else "User not found."
    )


@router.message(Command("unban"))
async def cmd_unban(
    message: Message, command: CommandObject, session: AsyncSession
) -> None:
    target = _parse_target(command, message)
    if target is None:
        await message.answer("Usage: <code>/unban &lt;user_id&gt;</code>")
        return
    ok = await UserRepository(session).set_banned(target, False)
    await message.answer(
        f"✅ User <code>{target}</code> unbanned." if ok else "User not found."
    )


@router.message(Command("grant_premium"))
async def cmd_grant_premium(
    message: Message, command: CommandObject, session: AsyncSession, bot: Bot
) -> None:
    parts = (command.args or "").split()
    if not parts:
        await message.answer(
            "Usage: <code>/grant_premium &lt;user_id&gt; [days]</code>"
        )
        return
    try:
        target = int(parts[0])
        days = int(parts[1]) if len(parts) > 1 else settings.premium_days
    except ValueError:
        await message.answer("Invalid arguments.")
        return

    ok = await UserRepository(session).grant_premium(target, days, provider="admin")
    if not ok:
        await message.answer("User not found (they must /start the bot first).")
        return
    await message.answer(f"⭐ Granted {days}d premium to <code>{target}</code>.")
    try:
        await bot.send_message(
            target, f"🎁 You've been granted <b>{days} days of Premium</b>! Enjoy."
        )
    except Exception:  # noqa: BLE001
        pass


@router.message(Command("revoke_premium"))
async def cmd_revoke_premium(
    message: Message, command: CommandObject, session: AsyncSession
) -> None:
    target = _parse_target(command, message)
    if target is None:
        await message.answer("Usage: <code>/revoke_premium &lt;user_id&gt;</code>")
        return
    ok = await UserRepository(session).revoke_premium(target)
    await message.answer(
        f"✅ Premium revoked for <code>{target}</code>." if ok else "User not found."
    )
