from datetime import date

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.deps import OwnerDep, SessionDep, UserDep
from app.models import ManualExpense, PurchaseBatch, PurchaseBatchItem, Shop, Sku
from app.services.fifo import distribute_extra, recompute_for_skus
from app.services.reports import MANUAL_CATEGORIES

router = APIRouter(prefix="/api", tags=["costs"])


class BatchItemIn(BaseModel):
    sku_id: int
    qty: int = Field(gt=0)
    unit_cost_uzs: int = Field(ge=0)


class BatchIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    arrived_at: date
    extra_cost_uzs: int = Field(0, ge=0)
    notes: str | None = None
    items: list[BatchItemIn] = Field(min_length=1)


async def _batch_out(session, b: PurchaseBatch) -> dict:
    skus = {s.id: s for s in (await session.scalars(
        select(Sku).where(Sku.id.in_([i.sku_id for i in b.items])))).all()}
    items = []
    for i in b.items:
        s = skus.get(i.sku_id)
        items.append({"id": i.id, "sku_id": i.sku_id, "title": s.product_title if s else None,
                      "sku_title": s.title if s else None, "shop_id": s.shop_id if s else None,
                      "qty": i.qty, "unit_cost_uzs": i.unit_cost_uzs, "unit_extra_uzs": i.unit_extra_uzs,
                      "landed_unit_cost": i.landed_unit_cost, "qty_remaining": i.qty_remaining})
    total_qty = sum(i.qty for i in b.items)
    return {"id": b.id, "title": b.title, "arrived_at": b.arrived_at, "extra_cost_uzs": b.extra_cost_uzs,
            "notes": b.notes, "items": items, "total_qty": total_qty,
            "remaining_qty": sum(i.qty_remaining for i in b.items),
            "total_cost": sum(i.qty * i.landed_unit_cost for i in b.items)}


async def _check_skus(session, org_id: int, sku_ids: list[int]) -> None:
    found = set((await session.scalars(select(Sku.id).join(Shop, Shop.id == Sku.shop_id)
                                        .where(Shop.org_id == org_id, Sku.id.in_(sku_ids)))).all())
    if missing := set(sku_ids) - found:
        raise HTTPException(400, f"SKU не найдены: {sorted(missing)}")


def _apply(b: PurchaseBatch, body: BatchIn) -> None:
    b.title, b.arrived_at, b.extra_cost_uzs, b.notes = body.title, body.arrived_at, body.extra_cost_uzs, body.notes
    extra = distribute_extra(body.extra_cost_uzs, [i.qty for i in body.items])
    b.items = [PurchaseBatchItem(sku_id=i.sku_id, qty=i.qty, unit_cost_uzs=i.unit_cost_uzs,
                                 unit_extra_uzs=extra, qty_remaining=i.qty) for i in body.items]


async def _load(session, org_id: int, batch_id: int) -> PurchaseBatch:
    b = await session.scalar(select(PurchaseBatch).options(selectinload(PurchaseBatch.items))
                             .where(PurchaseBatch.id == batch_id))
    if not b or b.org_id != org_id:
        raise HTTPException(404, "Партия не найдена")
    return b


@router.get("/batches")
async def list_batches(owner: OwnerDep, session: SessionDep):
    batches = (await session.scalars(
        select(PurchaseBatch).options(selectinload(PurchaseBatch.items))
        .where(PurchaseBatch.org_id == owner.org_id)
        .order_by(PurchaseBatch.arrived_at.desc(), PurchaseBatch.id.desc()))).all()
    return [await _batch_out(session, b) for b in batches]


@router.get("/batches/{batch_id}")
async def get_batch(batch_id: int, owner: OwnerDep, session: SessionDep):
    return await _batch_out(session, await _load(session, owner.org_id, batch_id))


@router.post("/batches")
async def create_batch(body: BatchIn, owner: OwnerDep, session: SessionDep):
    sku_ids = [i.sku_id for i in body.items]
    await _check_skus(session, owner.org_id, sku_ids)
    b = PurchaseBatch(org_id=owner.org_id)
    _apply(b, body)
    session.add(b)
    await session.flush()
    await recompute_for_skus(session, sku_ids)
    await session.commit()
    return await _batch_out(session, await _load(session, owner.org_id, b.id))


@router.put("/batches/{batch_id}")
async def update_batch(batch_id: int, body: BatchIn, owner: OwnerDep, session: SessionDep):
    b = await _load(session, owner.org_id, batch_id)
    old = [i.sku_id for i in b.items]
    new = [i.sku_id for i in body.items]
    await _check_skus(session, owner.org_id, new)
    _apply(b, body)
    await session.flush()
    await recompute_for_skus(session, list(set(old + new)))
    await session.commit()
    return await _batch_out(session, await _load(session, owner.org_id, b.id))


@router.delete("/batches/{batch_id}")
async def delete_batch(batch_id: int, owner: OwnerDep, session: SessionDep):
    b = await _load(session, owner.org_id, batch_id)
    sku_ids = [i.sku_id for i in b.items]
    await session.delete(b)
    await session.flush()
    await recompute_for_skus(session, sku_ids)
    await session.commit()
    return {"ok": True}


# ---- ручные расходы (реклама Instagram и др.)

class ExpenseIn(BaseModel):
    spent_on: date
    category: str
    amount_uzs: int = Field(gt=0)
    shop_id: int | None = None
    comment: str | None = None


@router.get("/expenses/categories")
async def expense_categories(user: UserDep):
    return [{"key": k, "label": v} for k, v in MANUAL_CATEGORIES.items()]


@router.get("/expenses")
async def list_expenses(user: UserDep, session: SessionDep, date_from: date | None = None,
                        date_to: date | None = None):
    q = select(ManualExpense).where(ManualExpense.org_id == user.org_id)
    if date_from:
        q = q.where(ManualExpense.spent_on >= date_from)
    if date_to:
        q = q.where(ManualExpense.spent_on <= date_to)
    rows = (await session.scalars(q.order_by(ManualExpense.spent_on.desc(), ManualExpense.id.desc()))).all()
    return [{"id": e.id, "spent_on": e.spent_on, "category": e.category,
             "category_label": MANUAL_CATEGORIES.get(e.category, e.category), "amount_uzs": e.amount_uzs,
             "shop_id": e.shop_id, "comment": e.comment} for e in rows]


@router.post("/expenses")
async def add_expense(body: ExpenseIn, user: UserDep, session: SessionDep):
    if body.category not in MANUAL_CATEGORIES:
        raise HTTPException(400, "Неизвестная категория")
    if body.shop_id:
        shop = await session.get(Shop, body.shop_id)
        if not shop or shop.org_id != user.org_id:
            raise HTTPException(404, "Магазин не найден")
    e = ManualExpense(org_id=user.org_id, **body.model_dump())
    session.add(e)
    await session.commit()
    return {"id": e.id}


@router.delete("/expenses/{expense_id}")
async def delete_expense(expense_id: int, user: UserDep, session: SessionDep):
    e = await session.get(ManualExpense, expense_id)
    if not e or e.org_id != user.org_id:
        raise HTTPException(404, "Расход не найден")
    await session.delete(e)
    await session.commit()
    return {"ok": True}
