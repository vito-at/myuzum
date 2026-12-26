"""Остатки: скорость продаж, «на сколько дней хватит», рекомендация дозаказа."""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import PurchaseBatch, PurchaseBatchItem, Sale, Shop, Sku
from app.uzum.images import uzum_image

COVERAGE_DAYS = 30  # на сколько дней продаж рассчитывать новую партию


def forecast(stock: int, velocity: float, lead: int, safety: int) -> dict:
    days_left = math.floor(stock / velocity) if velocity > 0 else None
    threshold = lead + safety
    if velocity <= 0:
        state = "no_sales" if stock > 0 else "out"
    elif stock <= 0:
        state = "out"
    elif days_left <= threshold:
        state = "reorder"
    elif days_left <= threshold + 14:
        state = "soon"
    else:
        state = "ok"
    need = max(0, math.ceil(velocity * (lead + safety + COVERAGE_DAYS)) - stock) if velocity > 0 else 0
    return {"days_left": days_left, "state": state, "reorder_qty": need}


async def stock_table(session: AsyncSession, org_id: int, shop_id: int | None) -> list[dict]:
    s = get_settings()
    q = select(Sku, Shop.name).join(Shop, Shop.id == Sku.shop_id).where(Shop.org_id == org_id,
                                                                      Sku.archived.is_(False))
    if shop_id:
        q = q.where(Sku.shop_id == shop_id)
    rows = (await session.execute(q)).all()
    sku_ids = [r[0].id for r in rows]
    since = datetime.now(UTC) - timedelta(days=s.velocity_window_days)

    sold: dict[int, int] = defaultdict(int)
    for sale in (await session.scalars(
        select(Sale).where(Sale.sku_id.in_(sku_ids), Sale.sale_at >= since, Sale.status != "CANCELED")
    )).all():
        sold[sale.sku_id] += max(0, sale.qty - sale.qty_cancelled - sale.qty_returned)

    # Текущая себестоимость = цена следующей по FIFO партии с остатком (или последней)
    unit_cost: dict[int, int] = {}
    in_batches: dict[int, int] = defaultdict(int)
    for it in (await session.scalars(
        select(PurchaseBatchItem).join(PurchaseBatch).where(PurchaseBatchItem.sku_id.in_(sku_ids))
        .order_by(PurchaseBatch.arrived_at.desc(), PurchaseBatch.id.desc())
    )).all():
        unit_cost.setdefault(it.sku_id, it.landed_unit_cost)
        if it.qty_remaining > 0:
            unit_cost[it.sku_id] = it.landed_unit_cost  # самая старая партия с остатком перезапишет
            in_batches[it.sku_id] += it.qty_remaining

    out = []
    for sku, shop_name in rows:
        stock = sku.qty_fbo + sku.qty_fbs
        velocity = sold[sku.id] / s.velocity_window_days
        if velocity == 0 and sku.uzum_avg_daily_sales:
            velocity = float(sku.uzum_avg_daily_sales)
        lead = sku.lead_time_days or s.reorder_lead_days
        f = forecast(stock, velocity, lead, s.reorder_safety_days)
        out.append({
            "sku_id": sku.id, "shop_id": sku.shop_id, "shop_name": shop_name,
            "uzum_sku_id": sku.uzum_sku_id, "title": sku.product_title or "", "sku_title": sku.title,
            "article": sku.article or sku.seller_sku_code, "barcode": sku.barcode,
            "image_url": uzum_image(sku.image_url),
            "price": sku.price, "qty_fbo": sku.qty_fbo, "qty_fbs": sku.qty_fbs, "stock": stock,
            "qty_defected": sku.qty_defected, "sold_window": sold[sku.id],
            "velocity": round(velocity, 2), "lead_time_days": lead,
            "unit_cost": unit_cost.get(sku.id), "stock_in_batches": in_batches.get(sku.id, 0), **f,
        })
    order = {"out": 0, "reorder": 1, "soon": 2, "ok": 3, "no_sales": 4}
    out.sort(key=lambda r: (order[r["state"]], r["days_left"] if r["days_left"] is not None else 10**9))
    return out
