"""Синхронизация данных Uzum → PostgreSQL. Все загрузки — идемпотентный upsert по ID Uzum."""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import (
    ApiKey,
    FboInvoice,
    FbsOrder,
    Product,
    Sale,
    SaleReturn,
    Shop,
    Sku,
    StockSnapshot,
    SyncRun,
    UzumExpense,
)
from app.security import decrypt_secret
from app.services.fifo import recompute_for_skus
from app.uzum.client import UzumAuthError, UzumClient, UzumDailyLimitError
from app.uzum.images import uzum_image

log = logging.getLogger("sync")


# ------------------------------------------------------------------ helpers


def now_utc() -> datetime:
    return datetime.now(UTC)


def parse_dt(v) -> datetime | None:
    if v in (None, "", 0):
        return None
    if isinstance(v, (int, float)):
        # Unix ms (finance) или секунды
        ts = v / 1000 if v > 10_000_000_000 else v
        return datetime.fromtimestamp(ts, UTC)
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=get_settings().tz).astimezone(UTC)


def to_unit(dt: datetime, unit: str) -> int:
    return int(dt.timestamp() * 1000) if unit == "ms" else int(dt.timestamp())


def norm(s: str | None) -> str:
    return " ".join((s or "").lower().split())


EXPENSE_RULES = [
    ("storage", ("storage", "хранен", "saqlash")),
    ("ads", ("advert", "реклам", "promo", "продвиж", "boost", "reklama", "marketing")),
    ("fine", ("fine", "штраф", "jarima", "penalty")),
    ("logistics", ("logist", "доставк", "deliver", "yetkazib")),
]


def expense_category(source: str | None, name: str | None) -> str:
    text = f"{source or ''} {name or ''}".lower()
    for cat, words in EXPENSE_RULES:
        if any(w in text for w in words):
            return cat
    return "other"


# ------------------------------------------------------------------ steps


async def sync_shops(session: AsyncSession, key: ApiKey, client: UzumClient) -> int:
    shops = await client.list_shops()
    for s in shops:
        stmt = insert(Shop).values(org_id=key.org_id, api_key_id=key.id,
                                   uzum_shop_id=s["id"], name=s.get("name") or str(s["id"]))
        stmt = stmt.on_conflict_do_update(
            index_elements=[Shop.org_id, Shop.uzum_shop_id],
            set_={"name": stmt.excluded.name, "api_key_id": key.id},
        )
        await session.execute(stmt)
    await session.flush()
    return len(shops)


async def sync_products(session: AsyncSession, shop: Shop, client: UzumClient) -> int:
    rows = 0
    async for card in client.iter_products(shop.uzum_shop_id):
        status = (card.get("status") or {}).get("value")
        image = uzum_image(card.get("previewImg") or card.get("image"))
        stmt = insert(Product).values(
            shop_id=shop.id, uzum_product_id=card["productId"], title=card.get("title") or "",
            category=card.get("category"), status=status, image_url=image,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[Product.shop_id, Product.uzum_product_id],
            set_={"title": stmt.excluded.title, "category": stmt.excluded.category,
                  "status": stmt.excluded.status, "image_url": stmt.excluded.image_url,
                  "updated_at": func.now()},
        ).returning(Product.id)
        product_id = (await session.execute(stmt)).scalar_one()

        for sku in card.get("skuList") or []:
            values = dict(
                shop_id=shop.id, product_id=product_id, uzum_sku_id=sku["skuId"],
                uzum_product_id=card["productId"],
                title=sku.get("skuTitle") or "", full_title=sku.get("skuFullTitle"),
                product_title=sku.get("productTitle") or card.get("title"),
                barcode=str(sku["barcode"]) if sku.get("barcode") is not None else None,
                article=sku.get("article"), seller_sku_code=sku.get("sellerItemCode"),
                price=sku.get("price"), image_url=uzum_image(sku.get("previewImage")) or image,
                qty_fbo=sku.get("quantityActive") or 0, qty_fbs=sku.get("quantityFbs") or 0,
                qty_pending=sku.get("quantityPending") or 0,
                qty_defected=sku.get("quantityDefected") or 0,
                qty_missing=sku.get("quantityMissing") or 0,
                uzum_avg_daily_sales=sku.get("avgdsales"),
                paid_storage_amount=sku.get("paidStorageAmount"),
                archived=bool(sku.get("archived")),
            )
            stmt = insert(Sku).values(**values)
            update = {k: stmt.excluded[k] for k in values if k not in ("shop_id", "uzum_sku_id")}
            update["updated_at"] = func.now()
            await session.execute(stmt.on_conflict_do_update(
                index_elements=[Sku.shop_id, Sku.uzum_sku_id], set_=update))
            rows += 1
    await session.flush()
    return rows


async def sync_fbs_stocks(session: AsyncSession, key: ApiKey, client: UzumClient) -> int:
    rows = 0
    shop_ids = select(Shop.id).where(Shop.api_key_id == key.id)
    async for it in client.iter_fbs_stocks():
        res = await session.execute(
            Sku.__table__.update()
            .where(Sku.uzum_sku_id == it["skuId"], Sku.shop_id.in_(shop_ids))
            .values(qty_fbs=it.get("amount") or 0)
        )
        rows += res.rowcount or 0
    return rows


async def sync_fbs_orders(session: AsyncSession, key: ApiKey, shops: list[Shop],
                          client: UzumClient, days: int) -> int:
    if not shops:
        return 0
    by_uzum = {s.uzum_shop_id: s for s in shops}
    to = now_utc()
    frm = to - timedelta(days=days)
    rows = 0
    async for o in client.iter_fbs_orders(list(by_uzum), int(frm.timestamp()), int(to.timestamp())):
        shop = by_uzum.get(o.get("shopId")) or shops[0]
        values = dict(
            shop_id=shop.id, uzum_order_id=o["id"], scheme=o.get("scheme"), status=o.get("status") or "",
            date_created=parse_dt(o.get("dateCreated")), accept_until=parse_dt(o.get("acceptUntil")),
            deliver_until=parse_dt(o.get("deliverUntil")), delivery_date=parse_dt(o.get("deliveryDate")),
            completed_date=parse_dt(o.get("completedDate")), date_cancelled=parse_dt(o.get("dateCancelled")),
            return_date=parse_dt(o.get("returnDate")), cancel_reason=o.get("cancelReason"),
            price=o.get("price"), raw=o,
        )
        stmt = insert(FbsOrder).values(**values)
        update = {k: stmt.excluded[k] for k in values if k not in ("shop_id", "uzum_order_id")}
        update["updated_at"] = func.now()
        update["status_changed_at"] = case(
            (FbsOrder.status != stmt.excluded.status, func.now()), else_=FbsOrder.status_changed_at)
        await session.execute(stmt.on_conflict_do_update(
            index_elements=[FbsOrder.shop_id, FbsOrder.uzum_order_id], set_=update))
        rows += 1
    await session.flush()
    return rows


async def detect_finance_unit(key: ApiKey, shops: list[Shop], client: UzumClient) -> str:
    """В спецификации не указано, в чём dateFrom/dateTo у finance-методов. Пробуем мс, затем секунды."""
    if key.finance_date_unit:
        return key.finance_date_unit
    ids = [s.uzum_shop_id for s in shops]
    to = now_utc()
    frm = to - timedelta(days=90)
    for unit in ("ms", "s"):
        data = await client.finance_orders_page(ids, to_unit(frm, unit), to_unit(to, unit), 0, 1)
        if data.get("orderItems") or (data.get("totalElements") or 0) > 0:
            key.finance_date_unit = unit
            log.info("finance date unit for key %s detected: %s", key.id, unit)
            return unit
    return "ms"  # данных нет — проверим при следующем синке


class SkuMatcher:
    """Сопоставление позиции финансового отчёта с SKU (в отчёте нет skuId)."""

    def __init__(self, skus: list[Sku]):
        self.by_code: dict[tuple[int, str], int] = {}
        self.by_title: dict[tuple[int, int | None, str], int] = {}
        self.by_product: dict[tuple[int, int], list[int]] = {}
        for s in skus:
            if s.seller_sku_code:
                self.by_code[(s.shop_id, norm(s.seller_sku_code))] = s.id
            for t in (s.title, s.full_title):
                if t:
                    self.by_title[(s.shop_id, s.uzum_product_id, norm(t))] = s.id
            if s.uzum_product_id is not None:
                self.by_product.setdefault((s.shop_id, s.uzum_product_id), []).append(s.id)

    def match(self, shop_id: int, product_id: int | None, sku_title: str | None,
              code: str | None) -> int | None:
        if code and (hit := self.by_code.get((shop_id, norm(code)))):
            return hit
        if sku_title and (hit := self.by_title.get((shop_id, product_id, norm(sku_title)))):
            return hit
        cands = self.by_product.get((shop_id, product_id or -1)) or []
        return cands[0] if len(cands) == 1 else None


async def sync_finance_orders(session: AsyncSession, key: ApiKey, shops: list[Shop],
                              client: UzumClient, days: int) -> int:
    if not shops:
        return 0
    unit = await detect_finance_unit(key, shops, client)
    by_uzum = {s.uzum_shop_id: s for s in shops}
    skus = (await session.scalars(select(Sku).where(Sku.shop_id.in_([s.id for s in shops])))).all()
    matcher = SkuMatcher(list(skus))
    to = now_utc()
    frm = to - timedelta(days=days)
    rows = 0
    batch: list[dict] = []
    async for it in client.iter_finance_orders(list(by_uzum), to_unit(frm, unit), to_unit(to, unit)):
        batch.append(it)
        if len(batch) >= 500:
            rows += await _upsert_sales(session, batch, by_uzum, matcher, shops[0])
            batch.clear()
    if batch:
        rows += await _upsert_sales(session, batch, by_uzum, matcher, shops[0])
    await session.flush()
    return rows


async def _upsert_sales(session: AsyncSession, items: list[dict], by_uzum: dict[int, Shop],
                        matcher: SkuMatcher, default_shop: Shop) -> int:
    ids = [it["id"] for it in items]
    existing = {
        (r.shop_id, r.uzum_item_id): r
        for r in (await session.execute(
            select(Sale.id, Sale.shop_id, Sale.uzum_item_id, Sale.qty_returned)
            .where(Sale.uzum_item_id.in_(ids))
        )).all()
    }
    now = now_utc()
    for it in items:
        shop = by_uzum.get(it.get("shopId")) or default_shop
        sale_at = parse_dt(it.get("date")) or now
        issued_at = parse_dt(it.get("dateIssued"))
        values = dict(
            shop_id=shop.id, uzum_item_id=it["id"], uzum_order_id=it.get("orderId"),
            uzum_product_id=it.get("productId"),
            sku_id=matcher.match(shop.id, it.get("productId"), it.get("skuTitle"), it.get("sellerSkuCode")),
            sku_title=it.get("skuTitle"), product_title=it.get("productTitle"),
            seller_sku_code=it.get("sellerSkuCode"), status=it.get("status") or "PROCESSING",
            sale_at=sale_at, issued_at=issued_at,
            seller_price=it.get("sellPrice") or it.get("sellerPrice") or 0, qty=it.get("amount") or 0,
            qty_returned=it.get("amountReturns") or 0, qty_cancelled=int(it.get("cancelled") or 0),
            commission=it.get("commission") or 0, logistic_fee=it.get("logisticDeliveryFee") or 0,
            seller_profit=it.get("sellerProfit"), withdrawn_profit=it.get("withdrawnProfit"),
            return_cause=it.get("returnCause"), raw=it,
        )
        stmt = insert(Sale).values(**values)
        update = {k: stmt.excluded[k] for k in values if k not in ("shop_id", "uzum_item_id")}
        update["updated_at"] = func.now()
        sale_id = (await session.execute(stmt.on_conflict_do_update(
            index_elements=[Sale.shop_id, Sale.uzum_item_id], set_=update).returning(Sale.id))).scalar_one()

        prev = existing.get((shop.id, it["id"]))
        # «Отменён до получения» Uzum тоже пишет в amountReturns, но это не возврат
        new_ret = 0 if values["status"] == "CANCELED" else values["qty_returned"]
        if prev is None and new_ret > 0:
            session.add(SaleReturn(sale_id=sale_id, qty=new_ret, return_at=max(issued_at or sale_at, sale_at),
                                   date_source="initial", cause=values["return_cause"]))
        elif prev is not None and new_ret > prev.qty_returned:
            session.add(SaleReturn(sale_id=sale_id, qty=new_ret - prev.qty_returned, return_at=now,
                                   date_source="detected", cause=values["return_cause"]))
        elif prev is not None and new_ret < prev.qty_returned:
            log.warning("sale %s: qty_returned decreased %s -> %s", sale_id, prev.qty_returned, new_ret)
    return len(items)


async def apply_exact_return_dates(session: AsyncSession, shop_ids: list[int]) -> None:
    """Для FBS/DBS-заказов Uzum отдаёт returnDate — уточняем дату возврата."""
    rows = (await session.execute(
        select(SaleReturn, FbsOrder.return_date)
        .join(Sale, Sale.id == SaleReturn.sale_id)
        .join(FbsOrder, (FbsOrder.uzum_order_id == Sale.uzum_order_id) & (FbsOrder.shop_id == Sale.shop_id))
        .where(Sale.shop_id.in_(shop_ids), FbsOrder.return_date.is_not(None),
               SaleReturn.date_source != "exact")
    )).all()
    for ret, rdate in rows:
        ret.return_at, ret.date_source = rdate, "exact"


async def sync_expenses(session: AsyncSession, key: ApiKey, shops: list[Shop],
                        client: UzumClient, days: int) -> int:
    if not shops:
        return 0
    unit = key.finance_date_unit or "ms"
    by_uzum = {s.uzum_shop_id: s for s in shops}
    to = now_utc()
    frm = to - timedelta(days=days)
    rows = 0
    async for p in client.iter_expenses(list(by_uzum), to_unit(frm, unit), to_unit(to, unit)):
        shop = by_uzum.get(p.get("shopId")) or shops[0]
        values = dict(
            shop_id=shop.id, uzum_id=p["id"], name=p.get("name"), source=p.get("source"),
            category=expense_category(p.get("source"), p.get("name")),
            amount_uzs=p.get("paymentPrice") or 0, qty=p.get("amount"), status=p.get("status"),
            type=p.get("type"),
            service_at=parse_dt(p.get("dateService")) or parse_dt(p.get("dateCreated")) or to, raw=p,
        )
        stmt = insert(UzumExpense).values(**values)
        update = {k: stmt.excluded[k] for k in values if k not in ("shop_id", "uzum_id", "category")}
        await session.execute(stmt.on_conflict_do_update(
            index_elements=[UzumExpense.shop_id, UzumExpense.uzum_id], set_=update))
        rows += 1
    await session.flush()
    return rows


async def snapshot_stocks(session: AsyncSession, shop_ids: list[int], day: date) -> int:
    skus = (await session.scalars(select(Sku).where(Sku.shop_id.in_(shop_ids))
                                  .execution_options(populate_existing=True))).all()
    for s in skus:
        stmt = insert(StockSnapshot).values(sku_id=s.id, snap_date=day, qty_fbo=s.qty_fbo, qty_fbs=s.qty_fbs)
        await session.execute(stmt.on_conflict_do_update(
            index_elements=[StockSnapshot.sku_id, StockSnapshot.snap_date],
            set_={"qty_fbo": stmt.excluded.qty_fbo, "qty_fbs": stmt.excluded.qty_fbs}))
    return len(skus)


async def sync_fbo_invoices(session: AsyncSession, shop: Shop, client: UzumClient) -> int:
    rows = 0
    async for inv in client.iter_fbo_invoices(shop.uzum_shop_id):
        res = inv.get("timeSlotReservation") or {}
        stock = inv.get("stock") or {}
        st = inv.get("invoiceStatus") or {}
        values = dict(
            shop_id=shop.id, uzum_invoice_id=inv["id"], invoice_number=inv.get("invoiceNumber"),
            status=st.get("value") or inv.get("status"), status_text=st.get("text"),
            stock_title=stock.get("title"), stock_address=stock.get("address"),
            slot_from=parse_dt(res.get("timeFrom")), slot_to=parse_dt(res.get("timeTo")),
            slot_status=res.get("status"), remaining_updates=inv.get("remainingAmountOfUpdates"),
            total_to_stock=inv.get("totalToStock"), total_accepted=inv.get("totalAccepted"),
            date_created=parse_dt(inv.get("dateCreated")), raw=inv,
        )
        stmt = insert(FboInvoice).values(**values)
        update = {k: stmt.excluded[k] for k in values if k not in ("shop_id", "uzum_invoice_id")}
        update["updated_at"] = func.now()
        await session.execute(stmt.on_conflict_do_update(
            index_elements=[FboInvoice.shop_id, FboInvoice.uzum_invoice_id], set_=update))
        rows += 1
    await session.flush()
    return rows


# ------------------------------------------------------------------ orchestration

STEPS_ALL = ("shops", "products", "stocks", "fbs_orders", "finance", "expenses", "fbo_invoices")


async def _run_step(session: AsyncSession, key: ApiKey, entity: str,
                    fn: Callable[[], Awaitable[int]], shop_id: int | None = None) -> bool:
    run = SyncRun(api_key_id=key.id, shop_id=shop_id, entity=entity)
    session.add(run)
    await session.commit()
    try:
        async with session.begin_nested():  # savepoint: ошибка шага откатывает только этот шаг
            rows = await fn()
        run.rows, run.status = rows, "ok"
        ok = True
    except (UzumAuthError, UzumDailyLimitError):
        raise
    except Exception as e:  # noqa: BLE001 — один упавший шаг не должен ронять остальные
        log.exception("sync step %s failed for key %s", entity, key.id)
        await session.refresh(key)
        run.status, run.error = "error", f"{type(e).__name__}: {e}"[:2000]
        ok = False
    run.finished_at = now_utc()
    await session.commit()
    return ok


async def sync_key(session: AsyncSession, key: ApiKey, steps: tuple[str, ...] = STEPS_ALL,
                   full: bool = False, client: UzumClient | None = None) -> None:
    """Полная синхронизация одного API-ключа (все его магазины)."""
    s = get_settings()
    own_client = client is None
    client = client or UzumClient(decrypt_secret(key.token_encrypted))
    key_id = key.id
    try:
        if "shops" in steps:
            await _run_step(session, key, "shops", lambda: sync_shops(session, key, client))
        shops = list((await session.scalars(
            select(Shop).where(Shop.api_key_id == key_id, Shop.is_active.is_(True)))).all())

        if "products" in steps:
            for shop in shops:
                await _run_step(session, key, "products", lambda sh=shop: sync_products(session, sh, client),
                                shop_id=shop.id)
        if "stocks" in steps:
            await _run_step(session, key, "stocks", lambda: sync_fbs_stocks(session, key, client))
        if "fbs_orders" in steps:
            await _run_step(session, key, "fbs_orders",
                            lambda: sync_fbs_orders(session, key, shops, client, s.sync_fbs_orders_days))
        if "finance" in steps:
            days = s.sync_finance_full_days if full else s.sync_finance_days
            await _run_step(session, key, "finance",
                            lambda: sync_finance_orders(session, key, shops, client, days))
        if "expenses" in steps:
            await _run_step(session, key, "expenses",
                            lambda: sync_expenses(session, key, shops, client, s.sync_expenses_days))

        if "fbo_invoices" in steps:
            for shop in shops:
                await _run_step(session, key, "fbo_invoices",
                                lambda sh=shop: sync_fbo_invoices(session, sh, client), shop_id=shop.id)

        shop_ids = [sh.id for sh in shops]
        if shop_ids:
            await apply_exact_return_dates(session, shop_ids)
            await recompute_for_skus(session, org_id=key.org_id)
            await snapshot_stocks(session, shop_ids, now_utc().astimezone(s.tz).date())
        key.status, key.last_ok_at, key.last_error = "ok", now_utc(), None
        await session.commit()
    except (UzumAuthError, UzumDailyLimitError) as e:
        await session.rollback()
        key = await session.get(ApiKey, key_id)
        key.status, key.last_error = "error", str(e)[:2000]
        await session.commit()
        log.error("sync key %s stopped: %s", key_id, e)
    finally:
        if own_client:
            await client.aclose()
