"""Router registration."""
from __future__ import annotations

from aiogram import Dispatcher

from bot.handlers import admin, callbacks, download, payments, start


def setup_routers(dp: Dispatcher) -> None:
    dp.include_router(admin.router)
    dp.include_router(start.router)
    dp.include_router(payments.router)
    dp.include_router(download.router)
    dp.include_router(callbacks.router)  # generic catch-all last


__all__ = ["setup_routers"]
