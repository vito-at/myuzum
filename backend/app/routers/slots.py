import re
from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy import select

from app.deps import OwnerDep, SessionDep, UserDep
from app.models import CabinetSession, FboInvoice, Shop, SlotHunt, SlotHuntEvent
from app.security import encrypt_secret
from app.uzum.cabinet import CabinetAuthError, CabinetClient, CabinetError, token_expiry

router = APIRouter(prefix="/api", tags=["slots"])

HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def hunt_out(h: SlotHunt) -> dict:
    return {"id": h.id, "invoice_id": h.invoice_id, "date_from": h.date_from, "date_to": h.date_to,
            "time_from": h.time_from, "time_to": h.time_to, "status": h.status, "status_reason": h.status_reason,
            "checks": h.checks, "last_checked_at": h.last_checked_at, "last_error": h.last_error,
            "booked_from": h.booked_from, "booked_to": h.booked_to, "created_at": h.created_at}


async def _invoice(session, org_id: int, invoice_id: int) -> FboInvoice:
    inv = await session.get(FboInvoice, invoice_id)
    shop = await session.get(Shop, inv.shop_id) if inv else None
    if not shop or shop.org_id != org_id:
        raise HTTPException(404, "Поставка не найдена")
    return inv


@router.get("/fbo/invoices")
async def list_invoices(user: UserDep, session: SessionDep, shop_id: int | None = None):
    q = (select(FboInvoice, Shop.name).join(Shop, Shop.id == FboInvoice.shop_id)
         .where(Shop.org_id == user.org_id))
    if shop_id:
        q = q.where(FboInvoice.shop_id == shop_id)
    rows = (await session.execute(q.order_by(FboInvoice.slot_from.desc().nulls_last(), FboInvoice.id.desc())
                                  .limit(300))).all()
    hunts = {h.invoice_id: h for h in (await session.scalars(
        select(SlotHunt).where(SlotHunt.org_id == user.org_id, SlotHunt.status.in_(["active", "paused"])))).all()}
    return [{"id": i.id, "shop": name, "uzum_invoice_id": i.uzum_invoice_id, "invoice_number": i.invoice_number,
             "status": i.status, "status_text": i.status_text, "stock_title": i.stock_title,
             "slot_from": i.slot_from, "slot_to": i.slot_to, "slot_status": i.slot_status,
             "remaining_updates": i.remaining_updates, "total_to_stock": i.total_to_stock,
             "total_accepted": i.total_accepted, "date_created": i.date_created,
             "hunt": hunt_out(hunts[i.id]) if i.id in hunts else None} for i, name in rows]


class HuntIn(BaseModel):
    invoice_id: int
    date_from: date
    date_to: date
    time_from: str | None = None
    time_to: str | None = None

    @field_validator("time_from", "time_to")
    @classmethod
    def _hhmm(cls, v):
        if v in (None, ""):
            return None
        if not HHMM.match(v):
            raise ValueError("Время в формате ЧЧ:ММ")
        return v


def cabinet_out(c: CabinetSession | None) -> dict:
    if c is None:
        return {"configured": False}
    return {"configured": c.status == "ok", "status": c.status, "token_hint": c.token_hint,
            "account_name": c.account_name, "expires_at": c.expires_at, "last_check_at": c.last_check_at,
            "last_error": c.last_error}


@router.get("/slot-hunts/provider")
async def provider_status(user: UserDep, session: SessionDep):
    c = await session.scalar(select(CabinetSession).where(CabinetSession.org_id == user.org_id))
    out = cabinet_out(c)
    return {"configured": out["configured"], "status": out.get("status"), "expires_at": out.get("expires_at")}


@router.get("/cabinet-session")
async def get_cabinet(owner: OwnerDep, session: SessionDep):
    return cabinet_out(await session.scalar(select(CabinetSession).where(CabinetSession.org_id == owner.org_id)))


class CabinetIn(BaseModel):
    token: str


@router.put("/cabinet-session")
async def put_cabinet(body: CabinetIn, owner: OwnerDep, session: SessionDep):
    token = body.token.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if len(token) < 20:
        raise HTTPException(400, "Это не похоже на токен кабинета")
    try:
        async with CabinetClient(token) as c:
            check = await c.check_token()
    except CabinetAuthError as e:
        raise HTTPException(400, "Кабинет Uzum не принял токен: он неверный или уже истёк") from e
    except CabinetError as e:
        raise HTTPException(502, f"Кабинет Uzum недоступен: {e}") from e
    now = datetime.now(UTC)
    c = await session.scalar(select(CabinetSession).where(CabinetSession.org_id == owner.org_id))
    if c is None:
        c = CabinetSession(org_id=owner.org_id, token_encrypted="")
        session.add(c)
    c.token_encrypted, c.token_hint = encrypt_secret(token), token[-4:]
    shops = ", ".join(x["title"] or str(x["id"]) for x in check.get("shops", []))
    c.account_name = " · ".join(x for x in (check.get("firstName"), shops) if x) or None
    c.seller_id = check.get("sellerId")
    # срок жизни токена кабинет не сообщает; по наблюдению ≈30 дней — показываем как ориентир
    c.status, c.last_error, c.last_check_at = "ok", None, now
    c.expires_at = token_expiry(check, now) or now + timedelta(days=30)
    await session.commit()
    return cabinet_out(c)


@router.delete("/cabinet-session")
async def delete_cabinet(owner: OwnerDep, session: SessionDep):
    c = await session.scalar(select(CabinetSession).where(CabinetSession.org_id == owner.org_id))
    if c:
        await session.delete(c)
        await session.commit()
    return {"ok": True}


@router.get("/slot-hunts")
async def list_hunts(user: UserDep, session: SessionDep):
    hunts = (await session.scalars(select(SlotHunt).where(SlotHunt.org_id == user.org_id)
                                   .order_by(SlotHunt.id.desc()).limit(100))).all()
    invs = {i.id: i for i in (await session.scalars(
        select(FboInvoice).where(FboInvoice.id.in_([h.invoice_id for h in hunts])))).all()}
    out = []
    for h in hunts:
        i = invs.get(h.invoice_id)
        out.append({**hunt_out(h), "invoice_number": i.invoice_number if i else None,
                    "stock_title": i.stock_title if i else None, "slot_from": i.slot_from if i else None,
                    "slot_to": i.slot_to if i else None})
    return out


@router.post("/slot-hunts")
async def create_hunt(body: HuntIn, user: UserDep, session: SessionDep):
    inv = await _invoice(session, user.org_id, body.invoice_id)
    if body.date_from > body.date_to:
        raise HTTPException(400, "Дата «с» позже даты «по»")
    if body.time_from and body.time_to and body.time_from >= body.time_to:
        raise HTTPException(400, "Время «с» должно быть раньше времени «до»")
    if inv.remaining_updates is not None and inv.remaining_updates <= 0:
        raise HTTPException(400, "Uzum больше не разрешает менять эту поставку (лимит изменений исчерпан)")
    # одно активное задание на поставку: старое отменяем
    for old in (await session.scalars(select(SlotHunt).where(
            SlotHunt.invoice_id == inv.id, SlotHunt.status.in_(["active", "paused"])))).all():
        old.status, old.status_reason = "cancelled", "Заменено новым заданием"
    h = SlotHunt(org_id=user.org_id, invoice_id=inv.id, date_from=body.date_from, date_to=body.date_to,
                 time_from=body.time_from, time_to=body.time_to, created_by=user.id)
    session.add(h)
    await session.flush()
    window = f"{body.date_from:%d.%m}–{body.date_to:%d.%m}"
    if body.time_from or body.time_to:
        window += f", {body.time_from or '00:00'}–{body.time_to or '24:00'}"
    session.add(SlotHuntEvent(hunt_id=h.id, kind="created", message=f"Задание создано: ищем слот {window}"))
    await session.commit()
    return hunt_out(h)


class HuntPatch(BaseModel):
    status: str


@router.patch("/slot-hunts/{hunt_id}")
async def patch_hunt(hunt_id: int, body: HuntPatch, user: UserDep, session: SessionDep):
    h = await session.get(SlotHunt, hunt_id)
    if not h or h.org_id != user.org_id:
        raise HTTPException(404, "Задание не найдено")
    allowed = {"active": {"paused", "cancelled"}, "paused": {"active", "cancelled"}}
    if body.status not in allowed.get(h.status, set()):
        raise HTTPException(400, "Нельзя изменить статус этого задания")
    h.status = body.status
    labels = {"paused": "Пауза", "active": "Возобновлено", "cancelled": "Отменено"}
    session.add(SlotHuntEvent(hunt_id=h.id, kind=body.status, message=labels[body.status]))
    await session.commit()
    return hunt_out(h)


@router.get("/slot-hunts/{hunt_id}/events")
async def hunt_events(hunt_id: int, user: UserDep, session: SessionDep):
    h = await session.get(SlotHunt, hunt_id)
    if not h or h.org_id != user.org_id:
        raise HTTPException(404, "Задание не найдено")
    ev = (await session.scalars(select(SlotHuntEvent).where(SlotHuntEvent.hunt_id == hunt_id)
                                .order_by(SlotHuntEvent.id.desc()).limit(200))).all()
    return [{"id": e.id, "kind": e.kind, "message": e.message, "created_at": e.created_at} for e in ev]

