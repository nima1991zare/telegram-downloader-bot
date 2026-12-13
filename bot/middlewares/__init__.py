"""Middleware registration helper."""
from __future__ import annotations

from aiogram import Dispatcher

from bot.middlewares.database import DatabaseMiddleware
from bot.middlewares.throttling import ThrottlingMiddleware
from bot.middlewares.user import UserMiddleware


def setup_middlewares(dp: Dispatcher) -> None:
    # Order matters: DB session first, then user, then throttle.
    dp.update.outer_middleware(DatabaseMiddleware())
    dp.update.outer_middleware(UserMiddleware())
    dp.message.middleware(ThrottlingMiddleware())
    dp.callback_query.middleware(ThrottlingMiddleware())


__all__ = ["setup_middlewares"]
