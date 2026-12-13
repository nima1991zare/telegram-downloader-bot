"""Thin async client for the @CryptoBot Crypto Pay API."""
from __future__ import annotations

from typing import Any

import aiohttp

from bot.config import settings

API_BASE = "https://pay.crypt.bot/api"


class CryptoBotError(Exception):
    pass


class CryptoBot:
    def __init__(self, token: str | None = None) -> None:
        self.token = token or settings.cryptobot_token

    @property
    def enabled(self) -> bool:
        return bool(self.token)

    async def _request(self, method: str, **params: Any) -> dict[str, Any]:
        if not self.token:
            raise CryptoBotError("CryptoBot token is not configured.")
        headers = {"Crypto-Pay-API-Token": self.token}
        async with aiohttp.ClientSession() as http:
            async with http.post(
                f"{API_BASE}/{method}", json=params, headers=headers, timeout=30
            ) as resp:
                data = await resp.json()
        if not data.get("ok"):
            raise CryptoBotError(str(data.get("error", "unknown error")))
        return data["result"]

    async def create_invoice(
        self, amount: float, asset: str, payload: str, description: str
    ) -> dict[str, Any]:
        return await self._request(
            "createInvoice",
            amount=str(amount),
            asset=asset,
            description=description,
            payload=payload,
            allow_comments=False,
            allow_anonymous=False,
            expires_in=1800,
        )

    async def get_invoice(self, invoice_id: str) -> dict[str, Any] | None:
        result = await self._request("getInvoices", invoice_ids=invoice_id)
        items = result.get("items") or []
        return items[0] if items else None


crypto_bot = CryptoBot()
