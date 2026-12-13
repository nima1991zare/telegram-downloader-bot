"""Monetization: Telegram Stars invoices + @CryptoBot crypto payments."""
from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.types import (
    CallbackQuery,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
)
from sqlalchemy.ext.asyncio import AsyncSession

from bot.config import settings
from bot.database.models import User
from bot.database.repositories import SubscriptionRepository
from bot.keyboards.inline import crypto_pay_keyboard
from bot.services.cryptobot import CryptoBotError, crypto_bot
from bot.utils.logging import get_logger

router = Router(name="payments")
log = get_logger("handler.payments")

STARS_PAYLOAD = "premium_stars_30d"


# ---------------- Telegram Stars ----------------
@router.callback_query(F.data == "buy:stars")
async def buy_stars(call: CallbackQuery, bot: Bot) -> None:
    prices = [LabeledPrice(label="Premium 30 days", amount=settings.stars_premium_price)]
    await bot.send_invoice(
        chat_id=call.message.chat.id,
        title="Premium — 30 days",
        description="Unlimited downloads, 1080p video & 320kbps audio, batch mode.",
        payload=STARS_PAYLOAD,
        currency="XTR",  # Telegram Stars
        prices=prices,
        start_parameter="premium",
    )
    await call.answer()


@router.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery, bot: Bot) -> None:
    # Always approve well-formed requests within a few seconds.
    ok = query.invoice_payload == STARS_PAYLOAD
    await bot.answer_pre_checkout_query(
        query.id,
        ok=ok,
        error_message=None if ok else "Invalid or expired invoice.",
    )


@router.message(F.successful_payment)
async def on_successful_payment(
    message: Message, session: AsyncSession, user: User
) -> None:
    sp = message.successful_payment
    sub_repo = SubscriptionRepository(session)
    charge_id = sp.telegram_payment_charge_id
    if await sub_repo.external_id_exists(charge_id):
        return  # idempotent — already processed

    await sub_repo.record_payment(
        user.id,
        provider="stars",
        amount=float(sp.total_amount),
        currency=sp.currency,
        days=settings.premium_days,
        external_id=charge_id,
        payload=sp.invoice_payload,
    )
    await message.answer(
        "🎉 <b>Payment received!</b>\n"
        f"Premium is active for {settings.premium_days} days. Enjoy unlimited downloads!"
    )
    log.info("stars_payment", user_id=user.id, amount=sp.total_amount)


# ---------------- Crypto (@CryptoBot) ----------------
@router.callback_query(F.data == "buy:crypto")
async def buy_crypto(call: CallbackQuery, user: User) -> None:
    if not crypto_bot.enabled:
        await call.answer("Crypto payments aren't configured.", show_alert=True)
        return
    try:
        invoice = await crypto_bot.create_invoice(
            amount=settings.crypto_premium_price,
            asset=settings.cryptobot_asset,
            payload=f"premium:{user.id}",
            description="Premium — 30 days",
        )
    except CryptoBotError as exc:
        log.error("crypto_invoice_failed", error=str(exc))
        await call.answer("Could not create an invoice. Try again later.", show_alert=True)
        return

    invoice_id = str(invoice["invoice_id"])
    pay_url = invoice.get("bot_invoice_url") or invoice.get("pay_url")
    await call.message.edit_text(
        f"💎 <b>Crypto Payment</b>\n\n"
        f"Amount: <b>{settings.crypto_premium_price} {settings.cryptobot_asset}</b>\n"
        f"Pay via the button, then tap <b>Verify</b>.",
        reply_markup=crypto_pay_keyboard(pay_url, invoice_id),
    )
    await call.answer()


@router.callback_query(F.data.startswith("cpay:"))
async def verify_crypto(call: CallbackQuery, session: AsyncSession, user: User) -> None:
    invoice_id = call.data.split(":", 1)[1]
    try:
        invoice = await crypto_bot.get_invoice(invoice_id)
    except CryptoBotError as exc:
        log.error("crypto_verify_failed", error=str(exc))
        await call.answer("Verification failed. Try again shortly.", show_alert=True)
        return

    if invoice is None:
        await call.answer("Invoice not found.", show_alert=True)
        return

    if invoice.get("status") != "paid":
        await call.answer("Payment not detected yet. Try again after paying.", show_alert=True)
        return

    sub_repo = SubscriptionRepository(session)
    ext_id = f"crypto:{invoice_id}"
    if await sub_repo.external_id_exists(ext_id):
        await call.answer("Already activated ✅")
        return

    await sub_repo.record_payment(
        user.id,
        provider="crypto",
        amount=float(invoice.get("amount", settings.crypto_premium_price)),
        currency=invoice.get("asset", settings.cryptobot_asset),
        days=settings.premium_days,
        external_id=ext_id,
        payload=invoice.get("payload"),
    )
    await call.message.edit_text(
        "🎉 <b>Crypto payment confirmed!</b>\n"
        f"Premium active for {settings.premium_days} days."
    )
    await call.answer("Activated ✅")
    log.info("crypto_payment", user_id=user.id, invoice_id=invoice_id)
