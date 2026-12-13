"""Inline keyboard builders."""
from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from bot.services.downloader import QualityOption


def quality_keyboard(token: str, options: list[QualityOption]) -> InlineKeyboardMarkup:
    """One button per quality. callback: dl:<token>:<option_key>"""
    builder = InlineKeyboardBuilder()
    for opt in options:
        builder.button(text=opt.label, callback_data=f"dl:{token}:{opt.key}")
    builder.button(text="❌ Cancel", callback_data=f"cancel:{token}")
    builder.adjust(2)
    return builder.as_markup()


def premium_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="⭐ Pay with Telegram Stars", callback_data="buy:stars")
    builder.button(text="💎 Pay with Crypto (USDT/TON)", callback_data="buy:crypto")
    builder.button(text="💳 Local Payment", callback_data="buy:local")
    builder.adjust(1)
    return builder.as_markup()


def crypto_pay_keyboard(invoice_url: str, invoice_id: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="💎 Open Invoice", url=invoice_url)
    builder.button(text="🔄 I've Paid — Verify", callback_data=f"cpay:{invoice_id}")
    builder.adjust(1)
    return builder.as_markup()


def main_menu_keyboard(is_premium: bool) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="📊 My Account", callback_data="account")
    if not is_premium:
        builder.button(text="⭐ Get Premium", callback_data="premium")
    builder.button(text="ℹ️ Help", callback_data="help")
    builder.adjust(2)
    return builder.as_markup()
