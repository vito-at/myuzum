"""Себестоимость по FIFO (по очереди поступления партий).

Правила:
- Партии одного SKU расходуются в порядке даты поступления.
- Продажа расходует отгруженные единицы (qty − отмены). Себестоимость фиксируется в sale.cogs_uzs.
- Возвращённые единицы возвращаются на склад: остаток партий считается по чистым единицам.
- Если партий не хватило — недостающие единицы считаются по цене последней партии (cogs_estimated=True).
- Если партий нет вообще — cogs_uzs = NULL («нет себестоимости»).
"""
from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PurchaseBatch, PurchaseBatchItem, Sale, Sku


@dataclass
class Lot:
    id: int
    qty: int
    unit_cost: int


@dataclass
class SaleUnits:
    id: int
    shipped: int  # отгружено (qty − отмены)
    returned: int


@dataclass
class SaleCost:
    cogs: int | None
    estimated: bool


def allocate(lots: list[Lot], sales: list[SaleUnits]) -> tuple[dict[int, SaleCost], dict[int, int]]:
    """lots и sales уже отсортированы по времени. Возвращает (себестоимость продаж, остатки партий)."""
    costs: dict[int, SaleCost] = {}
    if not lots:
        for s in sales:
            costs[s.id] = SaleCost(None if s.shipped > 0 else 0, False)
        return costs, {}

    # Проход 1: себестоимость отгруженных единиц
    remaining = [lot.qty for lot in lots]
    i = 0
    for s in sales:
        need, cost, estimated = s.shipped, 0, False
        while need > 0:
            while i < len(lots) and remaining[i] == 0:
                i += 1
            if i >= len(lots):
                cost += need * lots[-1].unit_cost
                estimated = True
                break
            take = min(need, remaining[i])
            cost += take * lots[i].unit_cost
            remaining[i] -= take
            need -= take
        costs[s.id] = SaleCost(cost, estimated)

    # Проход 2: фактические остатки партий с учётом возвратов
    left = [lot.qty for lot in lots]
    net = sum(max(0, s.shipped - s.returned) for s in sales)
    for idx in range(len(lots)):
        take = min(net, left[idx])
        left[idx] -= take
        net -= take
    return costs, {lot.id: left[k] for k, lot in enumerate(lots)}


async def recompute_for_skus(session: AsyncSession, sku_ids: list[int] | None = None,
                             org_id: int | None = None) -> None:
    """Пересчитать FIFO для указанных SKU (или для всех SKU организации)."""
    if sku_ids is None:
        q = select(Sku.id)
        if org_id is not None:
            from app.models import Shop
            q = q.join(Shop, Shop.id == Sku.shop_id).where(Shop.org_id == org_id)
        sku_ids = list((await session.scalars(q)).all())

    for sku_id in sku_ids:
        items = (await session.execute(
            select(PurchaseBatchItem)
            .join(PurchaseBatch, PurchaseBatch.id == PurchaseBatchItem.batch_id)
            .where(PurchaseBatchItem.sku_id == sku_id)
            .order_by(PurchaseBatch.arrived_at, PurchaseBatch.id, PurchaseBatchItem.id)
        )).scalars().all()
        sales = (await session.execute(
            select(Sale).where(Sale.sku_id == sku_id, Sale.status != "CANCELED")
            .order_by(Sale.sale_at, Sale.id)
        )).scalars().all()

        lots = [Lot(it.id, it.qty, it.landed_unit_cost) for it in items]
        # amount у Uzum уже за вычетом возвратов: возвращённые штуки не списаны и лежат на складе
        units = [SaleUnits(s.id, max(0, s.qty - s.qty_cancelled), 0) for s in sales]
        costs, left = allocate(lots, units)
        for s in sales:
            c = costs[s.id]
            s.cogs_uzs, s.cogs_estimated = c.cogs, c.estimated
        for it in items:
            it.qty_remaining = left.get(it.id, 0)

    # Продажи, отменённые полностью, себестоимости не имеют
    if sku_ids:
        cancelled = (await session.execute(
            select(Sale).where(Sale.sku_id.in_(sku_ids), Sale.status == "CANCELED")
        )).scalars().all()
        for s in cancelled:
            s.cogs_uzs, s.cogs_estimated = 0, False
    await session.flush()


def distribute_extra(extra_cost: int, qtys: list[int]) -> int:
    """Доля доп. расходов партии на единицу товара (поровну на каждую штуку)."""
    total = sum(qtys)
    return extra_cost // total if total > 0 else 0
