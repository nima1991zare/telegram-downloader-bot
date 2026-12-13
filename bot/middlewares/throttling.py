"""Redis leaky-bucket throttling to protect the bot from spam/flooding."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message, TelegramObject

from bot.cache.redis_client import redis_cache


class ThrottlingMiddleware(BaseMiddleware):
    def __init__(self, capacity: int = 5, rate: float = 0.5) -> None:
        self.capacity = capacity
        self.rate = rate

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user = data.get("event_from_user")
        if tg_user is None:
            return await handler(event, data)

        allowed = await redis_cache.allow_request(
            tg_user.id, capacity=self.capacity, rate=self.rate
        )
        if not allowed:
            if isinstance(event, CallbackQuery):
                await event.answer("⏳ Slow down a little.", show_alert=False)
            elif isinstance(event, Message):
                await event.answer("⏳ You're going too fast. Please wait a moment.")
            return None

        return await handler(event, data)
