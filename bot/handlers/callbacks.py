"""Generic / fallback callback handling (registered last)."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.types import CallbackQuery

router = Router(name="callbacks")


@router.callback_query(F.data == "noop")
async def noop(call: CallbackQuery) -> None:
    await call.answer()


@router.callback_query()
async def unknown(call: CallbackQuery) -> None:
    # Any callback not matched by other routers (e.g. expired inline buttons).
    await call.answer("This button is no longer active.", show_alert=False)
