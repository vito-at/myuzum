"""Клиент Uzum Seller OpenAPI.

Только методы, существующие в официальной спецификации (docs/uzum/openapi-*.json).
- Авторизация: заголовок `Authorization: <ключ>` без Bearer.
- Лимиты: учитываем заголовки X-RateLimit-* (token bucket + дневной лимит).
- Повторы: 429 / 5xx / сетевые ошибки — экспоненциальная задержка с джиттером, Retry-After.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.config import get_settings

log = logging.getLogger("uzum")

RETRY_STATUSES = {429, 500, 502, 503, 504}


class UzumError(Exception):
    def __init__(self, message: str, status: int | None = None, request_id: str | None = None):
        super().__init__(message)
        self.status = status
        self.request_id = request_id


class UzumAuthError(UzumError):
    """401/403: ключ неверный, нет доступа к магазину или не передан shopIds."""


class UzumDailyLimitError(UzumError):
    """Исчерпан дневной лимит запросов."""


class RateLimiter:
    def __init__(self, min_interval: float):
        self.min_interval = min_interval
        self._lock = asyncio.Lock()
        self._next_at = 0.0

    async def wait(self) -> None:
        async with self._lock:
            delay = self._next_at - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._next_at = time.monotonic() + self.min_interval

    def update(self, headers: httpx.Headers) -> None:
        remaining = _int(headers.get("x-ratelimit-remaining"))
        replenish = _int(headers.get("x-ratelimit-replenish-rate"))
        if remaining is not None and remaining <= 1 and replenish:
            self._next_at = max(self._next_at, time.monotonic() + 1.0 / replenish)
        per_day = _int(headers.get("x-ratelimit-remaining-per-day"))
        if per_day is not None and per_day <= 0:
            raise UzumDailyLimitError("Исчерпан дневной лимит запросов Uzum API")


def _int(v: str | None) -> int | None:
    try:
        return int(v) if v is not None else None
    except ValueError:
        return None


def _payload(data: Any) -> Any:
    """Часть методов оборачивает ответ в {payload, errors, ...}."""
    if isinstance(data, dict) and "payload" in data and ("errors" in data or "timestamp" in data):
        return data["payload"]
    return data


def _csv(ids: list[int]) -> str:
    return ",".join(str(i) for i in ids)


class UzumClient:
    def __init__(self, token: str, *, transport: httpx.AsyncBaseTransport | None = None,
                 sleep=asyncio.sleep):
        s = get_settings()
        self._client = httpx.AsyncClient(
            base_url=s.uzum_base_url.rstrip("/") + "/",
            headers={"Authorization": token, "Accept": "application/json", "Accept-Language": "ru"},
            timeout=s.uzum_timeout,
            transport=transport,
        )
        self._limiter = RateLimiter(s.uzum_min_interval)
        self._max_retries = s.uzum_max_retries
        self._sleep = sleep

    async def __aenter__(self) -> UzumClient:
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        attempt = 0
        while True:
            attempt += 1
            request_id = str(uuid.uuid4())
            await self._limiter.wait()
            started = time.monotonic()
            try:
                resp = await self._client.get(path.lstrip("/"), params=params,
                                              headers={"X-Request-Id": request_id})
            except httpx.TransportError as e:
                if attempt >= self._max_retries:
                    raise UzumError(f"Сетевая ошибка: {e!r}", request_id=request_id) from e
                await self._backoff(attempt, None)
                log.warning("uzum GET %s network error %r, retry %s", path, e, attempt)
                continue

            ms = int((time.monotonic() - started) * 1000)
            log.info("uzum GET %s %s %sms req=%s", path, resp.status_code, ms, request_id)
            self._limiter.update(resp.headers)

            if resp.status_code in (401, 403):
                raise UzumAuthError(
                    f"Доступ запрещён ({resp.status_code}): проверьте ключ и доступ к магазинам. "
                    f"{resp.text[:300]}",
                    status=resp.status_code, request_id=request_id,
                )
            if resp.status_code in RETRY_STATUSES and attempt < self._max_retries:
                await self._backoff(attempt, resp.headers.get("retry-after"))
                continue
            if resp.status_code >= 400:
                raise UzumError(f"Uzum API {resp.status_code}: {resp.text[:500]}",
                                status=resp.status_code, request_id=request_id)
            return resp.json()

    async def _backoff(self, attempt: int, retry_after: str | None) -> None:
        delay = _int(retry_after) if retry_after else None
        if delay is None:
            delay = min(60.0, 2 ** (attempt - 1)) + random.uniform(0, 0.5)
        await self._sleep(delay)

    # ------------------------------------------------------------------ методы API

    async def list_shops(self) -> list[dict]:
        """GET /v1/shops → [{id, name}]"""
        return _payload(await self.get("/v1/shops")) or []

    async def iter_products(self, shop_id: int, size: int = 100) -> AsyncIterator[dict]:
        """GET /v1/product/shop/{shopId} → productList[] (каждый с skuList[])."""
        page, seen = 0, 0
        while True:
            data = _payload(await self.get(f"/v1/product/shop/{shop_id}",
                                           {"page": page, "size": size, "filter": "ALL"}))
            items = (data or {}).get("productList") or []
            for it in items:
                yield it
            seen += len(items)
            total = (data or {}).get("totalProductsAmount")
            if not items or len(items) < size or (total is not None and seen >= total):
                return
            page += 1

    async def iter_fbs_stocks(self, size: int = 100) -> AsyncIterator[dict]:
        """GET /v3/fbs/sku/stocks — курсорный обход по skuId (остатки FBS/DBS по всем магазинам ключа)."""
        cursor = 0
        while True:
            data = _payload(await self.get("/v3/fbs/sku/stocks", {"skuIdFrom": cursor, "size": size}))
            items = (data or {}).get("skuAmountList") or []
            for it in items:
                yield it
            if len(items) < size:
                return
            cursor = items[-1]["skuId"]

    async def iter_fbs_orders(self, shop_ids: list[int], date_from_s: int, date_to_s: int,
                              status: str | None = None, size: int = 50) -> AsyncIterator[dict]:
        """GET /v2/fbs/orders. Даты — Unix-секунды (по спецификации)."""
        page, seen = 0, 0
        while True:
            data = _payload(await self.get("/v2/fbs/orders", {
                "shopIds": _csv(shop_ids), "status": status, "dateFrom": date_from_s,
                "dateTo": date_to_s, "page": page, "size": size,
            }))
            items = (data or {}).get("orders") or []
            for it in items:
                yield it
            seen += len(items)
            total = (data or {}).get("totalAmount")
            if len(items) < size or (total is not None and seen >= total):
                return
            page += 1

    async def finance_orders_page(self, shop_ids: list[int], date_from: int, date_to: int,
                                  page: int, size: int) -> dict:
        """GET /v1/finance/orders (group=false → SellerOrderItemDto)."""
        return _payload(await self.get("/v1/finance/orders", {
            "shopIds": _csv(shop_ids), "dateFrom": date_from, "dateTo": date_to,
            "group": "false", "page": page, "size": size,
        })) or {}

    async def iter_finance_orders(self, shop_ids: list[int], date_from: int, date_to: int,
                                  size: int = 100) -> AsyncIterator[dict]:
        page, seen = 0, 0
        while True:
            data = await self.finance_orders_page(shop_ids, date_from, date_to, page, size)
            items = data.get("orderItems") or []
            for it in items:
                yield it
            seen += len(items)
            total = data.get("totalElements")
            if len(items) < size or (total is not None and seen >= total):
                return
            page += 1

    async def iter_expenses(self, shop_ids: list[int], date_from: int, date_to: int,
                            size: int = 100) -> AsyncIterator[dict]:
        """GET /v1/finance/expenses → payload.payments[]"""
        page = 0
        while True:
            data = _payload(await self.get("/v1/finance/expenses", {
                "shopIds": _csv(shop_ids), "dateFrom": date_from, "dateTo": date_to,
                "page": page, "size": size,
            }))
            items = (data or {}).get("payments") or []
            for it in items:
                yield it
            if len(items) < size:
                return
            page += 1

    async def iter_fbo_invoices(self, shop_id: int, size: int = 50) -> AsyncIterator[dict]:
        """GET /v1/shop/{shopId}/invoice — накладные FBO-поставок (с забронированным тайм-слотом)."""
        page = 0
        while True:
            items = _payload(await self.get(f"/v1/shop/{shop_id}/invoice", {"page": page, "size": size})) or []
            for it in items:
                yield it
            if len(items) < size:
                return
            page += 1
