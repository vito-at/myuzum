"""Адаптер к внутренним запросам кабинета продавца Uzum (seller.uzum.uz) для слотов FBO-поставок.

Это НЕ официальный Seller OpenAPI: методы взяты из записи браузера (docs/uzum/cabinet/README.md)
и могут измениться без предупреждения. Используются только два действия:
  - POST /seller/shop/{shopId}/v2/invoice/time-slot/get  — свободные слоты для поставки
  - POST /seller/shop/{shopId}/v2/invoice/time-slot/set  — перенос поставки на слот
и проверка токена GET /seller/shop/.
"""
from __future__ import annotations

import logging
import time
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select

from app.db import SessionLocal
from app.models import CabinetSession, FboInvoice, Shop
from app.security import decrypt_secret
from app.services.slot_hunter import ProviderNotReady, Slot

log = logging.getLogger("cabinet")

BASE = "https://api-seller.uzum.uz/api"
HEADERS = {
    "Accept": "application/json",
    "Accept-Language": "ru-RU",
    "Origin": "https://seller.uzum.uz",
    "Referer": "https://seller.uzum.uz/",
}


class CabinetAuthError(Exception):
    """Токен кабинета недействителен или истёк."""


class CabinetError(Exception):
    pass


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def _from_ms(v: int) -> datetime:
    return datetime.fromtimestamp(v / 1000, UTC)


class CabinetClient:
    def __init__(self, token: str, transport: httpx.AsyncBaseTransport | None = None):
        self._client = httpx.AsyncClient(base_url=BASE, timeout=30, transport=transport,
                                         headers={**HEADERS, "Authorization": f"Bearer {token}"})
        self._token = token

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self._client.aclose()

    async def _request(self, method: str, path: str, **kw):
        try:
            resp = await self._client.request(method, path, **kw)
        except httpx.TransportError as e:
            raise CabinetError(f"Сетевая ошибка: {e!r}") from e
        if resp.status_code in (401, 403):
            raise CabinetAuthError(f"Кабинет отклонил токен (HTTP {resp.status_code})")
        if resp.status_code >= 400:
            raise CabinetError(f"Кабинет Uzum {resp.status_code}: {resp.text[:300]}")
        return resp.json() if resp.content else {}

    async def _post(self, path: str, **kw) -> dict:
        return await self._request("POST", path, **kw)

    async def check_token(self) -> dict:
        """Проверка токена обычным запросом кабинета: GET /seller/shop/ (список магазинов).
        /auth/seller/check_token не подходит — он требует служебную Basic-авторизацию сайта."""
        shops = await self._request("GET", "/seller/shop/")
        if not isinstance(shops, list):
            raise CabinetError("Кабинет вернул неожиданный ответ на список магазинов")
        info: dict = {"shops": [{"id": s.get("id"), "title": s.get("shopTitle")} for s in shops]}
        try:
            account = await self._request("GET", "/seller/account")
            info["firstName"] = (account or {}).get("name")
        except CabinetError:
            pass
        return info

    async def get_slots(self, uzum_shop_id: int, uzum_invoice_id: int, pool_source: str) -> list[Slot]:
        data = await self._post(f"/seller/shop/{uzum_shop_id}/v2/invoice/time-slot/get", json={
            "invoiceIds": [uzum_invoice_id], "poolSource": pool_source, "timeFrom": int(time.time() * 1000),
        })
        slots = ((data.get("payload") or {}).get("timeSlots")) or []
        return [Slot(_from_ms(s["timeFrom"]), _from_ms(s["timeTo"]), raw=s) for s in slots]

    async def set_slot(self, uzum_shop_id: int, uzum_invoice_id: int, stock_id: int, pool_source: str,
                       slot: Slot) -> dict:
        data = await self._post(f"/seller/shop/{uzum_shop_id}/v2/invoice/time-slot/set", json={
            "timeFrom": _ms(slot.start), "invoiceIds": [uzum_invoice_id], "stockId": stock_id,
            "poolSource": pool_source,
        })
        invoices = data.get("payload") or []
        inv = next((i for i in invoices if i.get("id") == uzum_invoice_id), None)
        res = (inv or {}).get("timeSlotReservation") or {}
        if not inv or res.get("timeFrom") != _ms(slot.start):
            raise CabinetError("Кабинет не подтвердил перенос на выбранный слот")
        return inv


def token_expiry(check: dict, now: datetime | None = None) -> datetime | None:
    """exp в ответе check_token — секунды до истечения (≈30 дней); на всякий случай поддерживаем и Unix-время."""
    exp = check.get("exp")
    if not isinstance(exp, (int, float)):
        return None
    now = now or datetime.now(UTC)
    if exp > 1_000_000_000:
        return datetime.fromtimestamp(exp, UTC)
    return now + timedelta(seconds=exp)


class CabinetProvider:
    """Реализация CabinetSlotProvider поверх токена кабинета, сохранённого в настройках."""

    def __init__(self, org_id: int, transport: httpx.AsyncBaseTransport | None = None):
        self.org_id = org_id
        self._transport = transport

    async def _token_and_shop(self, invoice: FboInvoice) -> tuple[str, int]:
        async with SessionLocal() as s:
            sess = await s.scalar(select(CabinetSession).where(CabinetSession.org_id == self.org_id))
            shop = await s.get(Shop, invoice.shop_id)
        if sess is None:
            raise ProviderNotReady("Доступ робота к кабинету не настроен: добавьте токен в «Настройках»")
        if sess.status == "expired":
            raise ProviderNotReady("Токен кабинета истёк — вставьте новый в «Настройках»")
        return decrypt_secret(sess.token_encrypted), shop.uzum_shop_id

    async def _mark(self, status: str, error: str | None) -> None:
        async with SessionLocal() as s:
            sess = await s.scalar(select(CabinetSession).where(CabinetSession.org_id == self.org_id))
            if sess:
                sess.status, sess.last_error, sess.last_check_at = status, error, datetime.now(UTC)
                await s.commit()

    @staticmethod
    def _stock(invoice: FboInvoice) -> tuple[int, str]:
        stock = (invoice.raw or {}).get("stock") or {}
        if stock.get("id") is None:
            raise ProviderNotReady("У поставки нет данных о складе — дождитесь синхронизации поставок")
        return int(stock["id"]), stock.get("poolSource") or "FULLFILMENT"

    async def list_slots(self, invoice: FboInvoice) -> list[Slot]:
        token, shop_id = await self._token_and_shop(invoice)
        _, pool = self._stock(invoice)
        try:
            async with CabinetClient(token, self._transport) as c:
                return await c.get_slots(shop_id, invoice.uzum_invoice_id, pool)
        except CabinetAuthError as e:
            await self._mark("expired", str(e))
            raise ProviderNotReady("Токен кабинета истёк — вставьте новый в «Настройках»") from e

    async def change_slot(self, invoice: FboInvoice, slot: Slot) -> None:
        token, shop_id = await self._token_and_shop(invoice)
        stock_id, pool = self._stock(invoice)
        try:
            async with CabinetClient(token, self._transport) as c:
                await c.set_slot(shop_id, invoice.uzum_invoice_id, stock_id, pool, slot)
        except CabinetAuthError as e:
            await self._mark("expired", str(e))
            raise ProviderNotReady("Токен кабинета истёк — вставьте новый в «Настройках»") from e
