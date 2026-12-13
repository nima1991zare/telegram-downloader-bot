"""Application entrypoint: wires config, DB, Redis, middlewares and routers."""
from __future__ import annotations

import asyncio

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode
from aiogram.types import BotCommand

from bot.cache.redis_client import redis_cache
from bot.config import settings
from bot.database.base import dispose_db, init_db
from bot.handlers import setup_routers
from bot.middlewares import setup_middlewares
from bot.utils.logging import get_logger, setup_logging

log = get_logger("main")


def build_bot() -> Bot:
    session = None
    if settings.telegram_api_url:
        # Self-hosted Bot API server (raises upload limit to 2GB).
        session = AiohttpSession(
            api=TelegramAPIServer.from_base(settings.telegram_api_url)
        )
    return Bot(
        token=settings.bot_token,
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


async def set_commands(bot: Bot) -> None:
    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Start the bot"),
            BotCommand(command="account", description="View your account"),
            BotCommand(command="help", description="How to use"),
        ]
    )


async def main() -> None:
    setup_logging()
    log.info("starting", version="1.0.0")

    await init_db()
    await redis_cache.connect()

    bot = build_bot()
    dp = Dispatcher()

    setup_middlewares(dp)
    setup_routers(dp)

    await set_commands(bot)

    try:
        me = await bot.get_me()
        log.info("bot_ready", username=me.username)
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await bot.session.close()
        await redis_cache.close()
        await dispose_db()
        log.info("stopped")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
