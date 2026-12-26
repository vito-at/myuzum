"""Расчёт выручки и прибыли.

- Продажи учитываются по ДАТЕ ЗАКАЗА (sale_at).
- Возвраты — по ДАТЕ ВОЗВРАТА (sale_returns.return_at), с датой заказа рядом.
- «Не выдано» — отгруженные, но ещё не выданные покупателю единицы (нет dateIssued).

Выручка            = Σ цена × (кол-во − отмены)
Возвраты           = Σ цена × возвращено (по дате возврата)
Валовая прибыль    = Выручка − Возвраты − Комиссия − Логистика − (Себестоимость − Себестоимость возвратов)
Чистая прибыль     = Валовая прибыль − Расходы Uzum (хранение, реклама, штрафы, прочее) − Ручные расходы
Маржинальность     = Чистая прибыль / (Выручка − Возвраты)
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import ManualExpense, Sale, SaleReturn, Shop, Sku, UzumExpense
from app.uzum.images import uzum_image

EXCLUDED_EXPENSE_STATUSES = {"CANCELED", "REFUNDED"}
MANUAL_CATEGORIES = {
    "ads_instagram": "Реклама Instagram",
    "ads_other": "Другая реклама",
    "packaging": "Упаковка",
    "salary": "Зарплаты",
    "other": "Прочее",
}
UZUM_EXPENSE_CATEGORIES = {
    "storage": "Хранение Uzum",
    "ads": "Реклама Uzum",
    "fine": "Штрафы",
    "logistics": "Логистика (доп.)",
    "other": "Прочие расходы Uzum",
}
# Поля, которые не видит менеджер
PRIVATE_FIELDS = {"cogs", "returns_cogs", "gross_profit", "net_profit", "margin", "missing_cost_units",
                  "profit", "unit_cost", "estimated_cost_units"}


def local_bounds(d_from: date, d_to: date) -> tuple[datetime, datetime]:
    tz = get_settings().tz
    start = datetime.combine(d_from, time.min, tz).astimezone(UTC)
    end = datetime.combine(d_to + timedelta(days=1), time.min, tz).astimezone(UTC)
    return start, end


def local_date(dt: datetime) -> date:
    return dt.astimezone(get_settings().tz).date()


def bucket_of(d: date, granularity: str) -> date:
    if granularity == "week":
        return d - timedelta(days=d.weekday())
    if granularity == "month":
        return d.replace(day=1)
    return d


@dataclass
class Totals:
    revenue: int = 0
    returns_amount: int = 0
    commission: int = 0
    logistics: int = 0
    cogs: int = 0
    returns_cogs: int = 0
    expenses_uzum: int = 0
    expenses_manual: int = 0
    units: int = 0
    returned_units: int = 0
    missing_cost_units: int = 0
    estimated_cost_units: int = 0
    orders: set = field(default_factory=set)
    cancelled_orders: set = field(default_factory=set)
    not_issued_units: int = 0
    not_issued_amount: int = 0
    to_withdraw: int = 0  # «К выводу» по данным Uzum — для сверки с кабинетом

    @property
    def net_revenue(self) -> int:
        # Uzum отдаёт количество (amount) уже за вычетом возвратов и отмен — выручка уже «чистая»,
        # возвраты показываем справочно и повторно не вычитаем.
        return self.revenue

    @property
    def gross_profit(self) -> int:
        return self.net_revenue - self.commission - self.logistics - self.cogs

    @property
    def net_profit(self) -> int:
        return self.gross_profit - self.expenses_uzum - self.expenses_manual

    def as_dict(self) -> dict:
        nr = self.net_revenue
        return {
            "revenue": self.revenue, "returns_amount": self.returns_amount, "net_revenue": nr,
            "commission": self.commission, "logistics": self.logistics, "cogs": self.cogs,
            "returns_cogs": self.returns_cogs, "expenses_uzum": self.expenses_uzum, "to_withdraw": self.to_withdraw,
            "expenses_manual": self.expenses_manual, "gross_profit": self.gross_profit,
            "net_profit": self.net_profit,
            "margin": round(self.net_profit / nr, 4) if nr else None,
            "orders": len(self.orders), "cancelled_orders": len(self.cancelled_orders),
            "units": self.units, "returned_units": self.returned_units,
            "avg_check": round(nr / len(self.orders)) if self.orders else 0,
            "missing_cost_units": self.missing_cost_units,
            "estimated_cost_units": self.estimated_cost_units,
            "not_issued_units": self.not_issued_units, "not_issued_amount": self.not_issued_amount,
        }


def is_order_logistics(e: UzumExpense) -> bool:
    """Списание/возврат логистики по конкретному заказу: эта сумма уже есть в самом заказе."""
    text = f"{e.source or ''} {e.name or ''}".lower()
    return "логист" in text and "по заказу" in text


def shipped_units(s: Sale) -> int:
    return 0 if s.status == "CANCELED" else max(0, s.qty - s.qty_cancelled)


def uzum_purchase_price(s: Sale) -> int:
    """Себестоимость, которую продавец указал в карточке Uzum (purchasePrice), за штуку."""
    try:
        return max(0, int((s.raw or {}).get("purchasePrice") or 0))
    except (TypeError, ValueError):
        return 0


def sale_cogs(s: Sale) -> tuple[int | None, bool]:
    """(себестоимость продажи, оценочная ли). Партии — в приоритете; иначе цена из карточки Uzum."""
    if s.cogs_uzs is not None:
        return s.cogs_uzs, bool(s.cogs_estimated)
    pp = uzum_purchase_price(s)
    if pp:
        return pp * shipped_units(s), True
    return None, False


def unit_cogs(s: Sale) -> int | None:
    sh = shipped_units(s)
    cogs, _ = sale_cogs(s)
    if cogs is None or sh == 0:
        return None
    return round(cogs / sh)


async def resolve_shops(session: AsyncSession, org_id: int, shop_id: int | None) -> list[Shop]:
    q = select(Shop).where(Shop.org_id == org_id)
    if shop_id:
        q = q.where(Shop.id == shop_id)
    return list((await session.scalars(q.order_by(Shop.id))).all())


async def compute(session: AsyncSession, org_id: int, shop_id: int | None, d_from: date, d_to: date,
                  granularity: str = "day", with_details: bool = True) -> dict:
    shops = await resolve_shops(session, org_id, shop_id)
    shop_ids = [s.id for s in shops]
    start, end = local_bounds(d_from, d_to)

    total = Totals()
    buckets: dict[date, Totals] = defaultdict(Totals)
    per_shop: dict[int, Totals] = defaultdict(Totals)
    per_item: dict[tuple, dict] = {}
    expenses_by_cat: dict[str, int] = defaultdict(int)

    if not shop_ids:
        return _result(total, buckets, per_shop, per_item, expenses_by_cat, shops, d_from, d_to,
                       granularity, with_details)

    sku_info = {
        s.id: s for s in (await session.scalars(select(Sku).where(Sku.shop_id.in_(shop_ids)))).all()
    }

    def item_row(s: Sale) -> dict:
        key = ("sku", s.sku_id) if s.sku_id else ("raw", s.shop_id, s.uzum_product_id, s.sku_title)
        row = per_item.get(key)
        if row is None:
            sku = sku_info.get(s.sku_id) if s.sku_id else None
            row = per_item[key] = {
                "sku_id": s.sku_id, "shop_id": s.shop_id,
                "title": (sku.product_title if sku else s.product_title) or "",
                "sku_title": (sku.title if sku else s.sku_title) or "",
                "image_url": uzum_image(sku.image_url if sku else (s.raw or {}).get("productImage")),
                "units": 0, "revenue": 0, "returns_amount": 0, "returned_units": 0, "commission": 0,
                "logistics": 0, "cogs": 0, "returns_cogs": 0, "missing_cost_units": 0,
            }
        return row

    # --- продажи по дате заказа
    sales = (await session.scalars(
        select(Sale).where(Sale.shop_id.in_(shop_ids), Sale.sale_at >= start, Sale.sale_at < end)
    )).all()
    for s in sales:
        d = local_date(s.sale_at)
        targets = (total, buckets[bucket_of(d, granularity)], per_shop[s.shop_id])
        sh = shipped_units(s)
        if s.status == "CANCELED":
            for t in targets:
                if s.uzum_order_id:
                    t.cancelled_orders.add(s.uzum_order_id)
            continue
        # sh может быть 0 у полностью возвращённого заказа: выручки нет, но логистику Uzum удерживает
        revenue = s.seller_price * sh
        cogs, is_est = sale_cogs(s)
        missing = sh if cogs is None else 0
        estimated = sh if is_est else 0
        not_issued = sh if s.issued_at is None else 0
        for t in targets:
            t.revenue += revenue
            t.commission += s.commission
            t.logistics += s.logistic_fee
            t.to_withdraw += s.seller_profit or 0
            t.cogs += cogs or 0
            t.units += sh
            t.missing_cost_units += missing
            t.estimated_cost_units += estimated
            if s.uzum_order_id:
                t.orders.add(s.uzum_order_id)
            t.not_issued_units += not_issued
            t.not_issued_amount += not_issued * s.seller_price
        row = item_row(s)
        row["units"] += sh
        row["revenue"] += revenue
        row["commission"] += s.commission
        row["logistics"] += s.logistic_fee
        row["cogs"] += cogs or 0
        row["missing_cost_units"] += missing

    # --- возвраты по дате возврата
    returns = (await session.execute(
        select(SaleReturn, Sale).join(Sale, Sale.id == SaleReturn.sale_id)
        .where(Sale.shop_id.in_(shop_ids), SaleReturn.return_at >= start, SaleReturn.return_at < end)
    )).all()
    # Справочно: из выручки возвраты уже исключены самим Uzum (amount — чистое количество).
    # Отменённые до получения заказы Uzum тоже помечает «возвратом» — их не показываем.
    for r, s in sorted(returns, key=lambda x: x[0].return_at):
        qty = r.qty
        if s.status == "CANCELED" or qty <= 0:
            continue
        d = local_date(r.return_at)
        amount = s.seller_price * qty
        uc = unit_cogs(s)
        rcogs = (uc or 0) * qty
        for t in (total, buckets[bucket_of(d, granularity)], per_shop[s.shop_id]):
            t.returns_amount += amount
            t.returns_cogs += rcogs
            t.returned_units += qty
        row = item_row(s)
        row["returns_amount"] += amount
        row["returned_units"] += qty
        row["returns_cogs"] += rcogs

    # --- расходы Uzum
    exps = (await session.scalars(
        select(UzumExpense).where(UzumExpense.shop_id.in_(shop_ids), UzumExpense.service_at >= start,
                                  UzumExpense.service_at < end)
    )).all()
    for e in exps:
        if (e.status or "").upper() in EXCLUDED_EXPENSE_STATUSES:
            continue
        if is_order_logistics(e):  # уже учтена в заказе (logisticDeliveryFee) — не считаем дважды
            continue
        amount = -e.amount_uzs if (e.type or "").upper() == "INCOME" else e.amount_uzs
        d = local_date(e.service_at)
        for t in (total, buckets[bucket_of(d, granularity)], per_shop[e.shop_id]):
            t.expenses_uzum += amount
        expenses_by_cat[f"uzum:{e.category}"] += amount

    # --- ручные расходы (общие — только при просмотре всех магазинов)
    mq = select(ManualExpense).where(ManualExpense.org_id == org_id, ManualExpense.spent_on >= d_from,
                                     ManualExpense.spent_on <= d_to)
    if shop_id:
        mq = mq.where(ManualExpense.shop_id == shop_id)
    for m in (await session.scalars(mq)).all():
        targets = [total, buckets[bucket_of(m.spent_on, granularity)]]
        if m.shop_id:
            targets.append(per_shop[m.shop_id])
        for t in targets:
            t.expenses_manual += m.amount_uzs
        expenses_by_cat[f"manual:{m.category}"] += m.amount_uzs

    return _result(total, buckets, per_shop, per_item, expenses_by_cat, shops, d_from, d_to,
                   granularity, with_details)


def _result(total, buckets, per_shop, per_item, expenses_by_cat, shops, d_from, d_to, granularity,
            with_details) -> dict:
    out: dict = {"summary": total.as_dict()}
    if not with_details:
        return out

    # Ряд с пустыми периодами, чтобы график был непрерывным
    series = []
    d = bucket_of(d_from, granularity)
    while d <= d_to:
        t = buckets.get(d, Totals())
        row = t.as_dict()
        series.append({"date": d.isoformat(), "revenue": row["revenue"], "net_revenue": row["net_revenue"],
                       "returns_amount": row["returns_amount"], "gross_profit": row["gross_profit"],
                       "net_profit": row["net_profit"], "orders": row["orders"], "units": row["units"]})
        if granularity == "week":
            d += timedelta(days=7)
        elif granularity == "month":
            d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)
        else:
            d += timedelta(days=1)
    out["series"] = series

    items = []
    for row in per_item.values():
        nr = row["revenue"]
        profit = nr - row["commission"] - row["logistics"] - row["cogs"]
        items.append({**row, "net_revenue": nr, "profit": profit,
                      "margin": round(profit / nr, 4) if nr else None})
    items.sort(key=lambda x: x["profit"], reverse=True)
    out["products"] = items

    names = {s.id: s.name for s in shops}
    out["by_shop"] = [{"shop_id": sid, "name": names.get(sid, str(sid)), **per_shop[sid].as_dict()}
                      for sid in names if sid in per_shop]

    labels = {**{f"uzum:{k}": v for k, v in UZUM_EXPENSE_CATEGORIES.items()},
              **{f"manual:{k}": v for k, v in MANUAL_CATEGORIES.items()}}
    out["expenses"] = [{"key": k, "label": labels.get(k, k), "amount": v}
                       for k, v in sorted(expenses_by_cat.items(), key=lambda kv: -kv[1])]
    out["period"] = {"from": d_from.isoformat(), "to": d_to.isoformat(), "granularity": granularity}
    return out


def strip_private(obj):
    """Убрать себестоимость и прибыль для роли «менеджер»."""
    if isinstance(obj, dict):
        return {k: strip_private(v) for k, v in obj.items() if k not in PRIVATE_FIELDS}
    if isinstance(obj, list):
        return [strip_private(v) for v in obj]
    return obj
