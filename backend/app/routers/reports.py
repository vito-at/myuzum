from datetime import date, datetime, timedelta

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select

from app.config import get_settings
from app.deps import SessionDep, UserDep
from app.models import FbsOrder, Sale, SaleReturn, Shop, Sku
from app.services.reports import compute, local_bounds, strip_private
from app.services.stock import stock_table
from app.uzum.images import uzum_image

router = APIRouter(prefix="/api", tags=["reports"])


def today() -> date:
    return datetime.now(get_settings().tz).date()


def period(date_from: date | None, date_to: date | None) -> tuple[date, date]:
    d_to = date_to or today()
    d_from = date_from or d_to - timedelta(days=29)
    if d_from > d_to:
        raise HTTPException(400, "Дата начала позже даты конца")
    if (d_to - d_from).days > 731:
        raise HTTPException(400, "Период не больше 2 лет")
    return d_from, d_to


@router.get("/dashboard")
async def dashboard(user: UserDep, session: SessionDep, shop_id: int | None = None,
                    date_from: date | None = None, date_to: date | None = None,
                    granularity: str = Query("day", pattern="^(day|week|month)$")):
    d_from, d_to = period(date_from, date_to)
    data = await compute(session, user.org_id, shop_id, d_from, d_to, granularity)
    length = (d_to - d_from).days + 1
    prev = await compute(session, user.org_id, shop_id, d_from - timedelta(days=length),
                         d_from - timedelta(days=1), with_details=False)
    data["previous"] = prev["summary"]
    data["previous_period"] = {"from": (d_from - timedelta(days=length)).isoformat(),
                               "to": (d_from - timedelta(days=1)).isoformat()}
    return data if user.role == "owner" else strip_private(data)


@router.get("/stock")
async def stock(user: UserDep, session: SessionDep, shop_id: int | None = None):
    data = await stock_table(session, user.org_id, shop_id)
    return data if user.role == "owner" else strip_private(data)


class SkuPatch(BaseModel):
    lead_time_days: int | None = None


@router.patch("/skus/{sku_id}")
async def patch_sku(sku_id: int, body: SkuPatch, user: UserDep, session: SessionDep):
    sku = await session.get(Sku, sku_id)
    shop = await session.get(Shop, sku.shop_id) if sku else None
    if not shop or shop.org_id != user.org_id:
        raise HTTPException(404, "SKU не найден")
    sku.lead_time_days = body.lead_time_days
    await session.commit()
    return {"ok": True}


@router.get("/skus")
async def list_skus(user: UserDep, session: SessionDep, shop_id: int | None = None, q: str | None = None):
    """Справочник SKU для выбора в партиях."""
    stmt = select(Sku, Shop.name).join(Shop, Shop.id == Sku.shop_id).where(Shop.org_id == user.org_id)
    if shop_id:
        stmt = stmt.where(Sku.shop_id == shop_id)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(Sku.product_title.ilike(like) | Sku.title.ilike(like) | Sku.article.ilike(like)
                          | Sku.barcode.ilike(like) | Sku.seller_sku_code.ilike(like))
    rows = (await session.execute(stmt.order_by(Sku.product_title, Sku.title).limit(1000))).all()
    return [{"id": s.id, "shop_id": s.shop_id, "shop_name": n, "title": s.product_title, "sku_title": s.title,
             "article": s.article or s.seller_sku_code, "barcode": s.barcode, "image_url": uzum_image(s.image_url),
             "archived": s.archived} for s, n in rows]


@router.get("/orders/problems")
async def problems(user: UserDep, session: SessionDep, shop_id: int | None = None, days: int = 30):
    """Зависшие, отменённые, возвраты, не выданные."""
    shops = (await session.scalars(select(Shop).where(Shop.org_id == user.org_id))).all()
    names = {s.id: s.name for s in shops}
    shop_ids = [shop_id] if shop_id in names else list(names)
    now = datetime.now(get_settings().tz)
    since, _ = local_bounds(now.date() - timedelta(days=days), now.date())
    stale_after = timedelta(days=3)

    stuck = []
    for o in (await session.scalars(select(FbsOrder).where(
        FbsOrder.shop_id.in_(shop_ids),
        FbsOrder.status.in_(["CREATED", "PACKING", "PENDING_DELIVERY", "DELIVERING",
                             "PENDING_CANCELLATION", "ACCEPTED_AT_DP"])))).all():
        reason = None
        if o.status == "CREATED" and o.accept_until and o.accept_until < now:
            reason = "Не подтверждён вовремя"
        elif o.status in ("PACKING", "PENDING_DELIVERY") and o.deliver_until and o.deliver_until < now:
            reason = "Не сдан в срок"
        elif o.status == "PENDING_CANCELLATION":
            reason = "Ожидает отмены"
        elif o.status_changed_at < now - stale_after:
            reason = f"В статусе {o.status} больше {stale_after.days} дн."
        if reason:
            stuck.append({"order_id": o.uzum_order_id, "shop": names[o.shop_id], "scheme": o.scheme,
                          "status": o.status, "reason": reason, "date_created": o.date_created,
                          "accept_until": o.accept_until, "deliver_until": o.deliver_until, "price": o.price})

    # Причину отмены Uzum отдаёт только у заказов FBS/DBS (cancelReason); у FBO её в API нет
    fbs_cancelled = {(o.shop_id, o.uzum_order_id): o for o in (await session.scalars(select(FbsOrder).where(
        FbsOrder.shop_id.in_(shop_ids), FbsOrder.date_created >= since,
        (FbsOrder.status == "CANCELED") | FbsOrder.cancel_reason.is_not(None)))).all()}

    cancelled = []
    seen: set = set()
    for s in (await session.scalars(select(Sale).where(
        Sale.shop_id.in_(shop_ids), Sale.sale_at >= since,
        (Sale.status.in_(["CANCELED", "PARTIALLY_CANCELLED"])) | (Sale.qty_cancelled > 0))
        .order_by(Sale.sale_at.desc()))).all():
        o = fbs_cancelled.get((s.shop_id, s.uzum_order_id))
        # у отменённого Uzum ставит amount=0, а отменённые штуки — в amountReturns
        qty = (s.qty_returned or 1) if s.status == "CANCELED" else s.qty_cancelled
        seen.add((s.shop_id, s.uzum_order_id))
        cancelled.append({"order_id": s.uzum_order_id, "shop": names[s.shop_id], "title": s.product_title,
                          "sku_title": s.sku_title, "status": s.status, "qty": s.qty, "qty_cancelled": qty,
                          "amount": s.seller_price * qty, "sale_at": s.sale_at,
                          "scheme": o.scheme if o else None, "reason": o.cancel_reason if o else None,
                          "cancelled_at": o.date_cancelled if o else None})
    for key, o in fbs_cancelled.items():
        if key not in seen and o.status == "CANCELED":
            cancelled.append({"order_id": o.uzum_order_id, "shop": names[o.shop_id], "title": None,
                              "sku_title": None, "status": "CANCELED", "qty": None, "qty_cancelled": None,
                              "amount": o.price, "sale_at": o.date_created, "scheme": o.scheme,
                              "reason": o.cancel_reason, "cancelled_at": o.date_cancelled})
    cancelled.sort(key=lambda c: c["sale_at"] or now, reverse=True)

    returns = []
    for r, s in (await session.execute(
        select(SaleReturn, Sale).join(Sale, Sale.id == SaleReturn.sale_id)
        .where(Sale.shop_id.in_(shop_ids), SaleReturn.return_at >= since)
        .order_by(SaleReturn.return_at.desc()))).all():
        returns.append({"order_id": s.uzum_order_id, "shop": names[s.shop_id], "title": s.product_title,
                        "sku_title": s.sku_title, "qty": r.qty, "amount": s.seller_price * r.qty,
                        "return_at": r.return_at, "date_exact": r.date_source == "exact",
                        "date_source": r.date_source, "sale_at": s.sale_at, "cause": r.cause})

    not_issued = []
    for s in (await session.scalars(select(Sale).where(
        Sale.shop_id.in_(shop_ids), Sale.issued_at.is_(None), Sale.status != "CANCELED")
        .order_by(Sale.sale_at))).all():
        units = max(0, s.qty - s.qty_cancelled)  # amount у Uzum уже без возвратов
        if units:
            not_issued.append({"order_id": s.uzum_order_id, "shop": names[s.shop_id], "title": s.product_title,
                               "sku_title": s.sku_title, "qty": units, "amount": units * s.seller_price,
                               "sale_at": s.sale_at, "days": (now - s.sale_at).days})

    return {"stuck": stuck, "cancelled": cancelled, "returns": returns, "not_issued": not_issued}
