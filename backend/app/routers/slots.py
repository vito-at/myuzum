import re
from datetime import date

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, field_validator
from sqlalchemy import select

from app.deps import SessionDep, UserDep
from app.models import ApiKey, FboInvoice, Shop, SlotHunt, SlotHuntEvent
from app.security import decrypt_secret
from app.services.slot_hunter import change_blocker, display_number, precheck
from app.sync.service import sync_fbo_invoices
from app.uzum.client import UzumAuthError, UzumClient, UzumError

router = APIRouter(prefix="/api", tags=["slots"])

HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def hunt_out(h: SlotHunt) -> dict:
    return {"id": h.id, "invoice_id": h.invoice_id, "date_from": h.date_from, "date_to": h.date_to,
            "time_from": h.time_from, "time_to": h.time_to, "status": h.status, "status_reason": h.status_reason,
            "checks": h.checks, "last_checked_at": h.last_checked_at, "last_error": h.last_error,
            "booked_from": h.booked_from, "booked_to": h.booked_to, "created_at": h.created_at,
            "last_seen": h.last_seen}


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
    rows = (await session.execute(q.order_by(FboInvoice.uzum_invoice_id.desc()).limit(300))).all()
    hunts = {h.invoice_id: h for h in (await session.scalars(
        select(SlotHunt).where(SlotHunt.org_id == user.org_id, SlotHunt.status.in_(["active", "paused"])))).all()}
    return [{"id": i.id, "shop": name, "uzum_invoice_id": i.uzum_invoice_id, "invoice_number": display_number(i),
             "full_price": (i.raw or {}).get("fullPrice"), "blocked_reason": change_blocker(i),
             "status": i.status, "status_text": i.status_text, "stock_title": i.stock_title,
             "slot_from": i.slot_from, "slot_to": i.slot_to, "slot_status": i.slot_status,
             "remaining_updates": i.remaining_updates, "total_to_stock": i.total_to_stock,
             "total_accepted": i.total_accepted, "date_created": i.date_created,
             "hunt": hunt_out(hunts[i.id]) if i.id in hunts else None} for i, name in rows]


@router.post("/fbo/invoices/refresh")
async def refresh_invoices(user: UserDep, session: SessionDep):
    """Сразу перечитать поставки из Uzum (официальный API) и закрыть задания у отменённых/принятых поставок."""
    keys = (await session.scalars(select(ApiKey).where(ApiKey.org_id == user.org_id))).all()
    if not keys:
        raise HTTPException(400, "API-ключ Uzum не подключён")
    updated = 0
    for key in keys:
        shops = (await session.scalars(select(Shop).where(Shop.api_key_id == key.id,
                                                          Shop.is_active.is_(True)))).all()
        try:
            async with UzumClient(decrypt_secret(key.token_encrypted)) as client:
                for shop in shops:
                    updated += await sync_fbo_invoices(session, shop, client)
        except UzumAuthError as e:
            raise HTTPException(400, f"Uzum отклонил API-ключ: {e}") from e
        except UzumError as e:
            raise HTTPException(502, f"Uzum API недоступен: {e}") from e
    for hunt in (await session.scalars(select(SlotHunt).where(
            SlotHunt.org_id == user.org_id, SlotHunt.status.in_(["active", "paused"])))).all():
        await precheck(session, hunt)
    await session.commit()
    return {"updated": updated}


class WindowIn(BaseModel):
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


class HuntIn(WindowIn):
    invoice_id: int


def _window_text(date_from: date, date_to: date, time_from: str | None, time_to: str | None) -> str:
    w = f"{date_from:%d.%m}–{date_to:%d.%m}"
    if time_from or time_to:
        w += f", {time_from or '00:00'}–{time_to or '24:00'}"
    return w


def _check_window(body: WindowIn) -> None:
    if body.date_from > body.date_to:
        raise HTTPException(400, "Дата «с» позже даты «по»")
    if body.time_from and body.time_to and body.time_from >= body.time_to:
        raise HTTPException(400, "Время «с» должно быть раньше времени «до»")


@router.get("/slot-hunts/provider")
async def provider_status(user: UserDep, session: SessionDep):
    from app.routers.extension import extension_state
    return await extension_state(session, user.org_id)


@router.get("/slot-hunts")
async def list_hunts(user: UserDep, session: SessionDep):
    hunts = (await session.scalars(select(SlotHunt).where(SlotHunt.org_id == user.org_id)
                                   .order_by(SlotHunt.id.desc()).limit(100))).all()
    invs = {i.id: i for i in (await session.scalars(
        select(FboInvoice).where(FboInvoice.id.in_([h.invoice_id for h in hunts])))).all()}
    out = []
    for h in hunts:
        i = invs.get(h.invoice_id)
        out.append({**hunt_out(h), "invoice_number": display_number(i) if i else None,
                    "stock_title": i.stock_title if i else None, "slot_from": i.slot_from if i else None,
                    "slot_to": i.slot_to if i else None})
    return out


@router.post("/slot-hunts")
async def create_hunt(body: HuntIn, user: UserDep, session: SessionDep):
    inv = await _invoice(session, user.org_id, body.invoice_id)
    _check_window(body)
    if blocker := change_blocker(inv):
        raise HTTPException(400, blocker)
    # одно активное задание на поставку: старое отменяем
    for old in (await session.scalars(select(SlotHunt).where(
            SlotHunt.invoice_id == inv.id, SlotHunt.status.in_(["active", "paused"])))).all():
        old.status, old.status_reason = "cancelled", "Заменено новым заданием"
    h = SlotHunt(org_id=user.org_id, invoice_id=inv.id, date_from=body.date_from, date_to=body.date_to,
                 time_from=body.time_from, time_to=body.time_to, created_by=user.id)
    session.add(h)
    await session.flush()
    window = _window_text(body.date_from, body.date_to, body.time_from, body.time_to)
    session.add(SlotHuntEvent(hunt_id=h.id, kind="created", message=f"Задание создано: ищем слот {window}"))
    await session.commit()
    return hunt_out(h)


@router.put("/slot-hunts/{hunt_id}")
async def edit_hunt(hunt_id: int, body: WindowIn, user: UserDep, session: SessionDep):
    """Изменить окно дат/времени у активного задания или задания на паузе — без отмены."""
    h = await session.get(SlotHunt, hunt_id)
    if not h or h.org_id != user.org_id:
        raise HTTPException(404, "Задание не найдено")
    if h.status not in ("active", "paused"):
        raise HTTPException(400, "Задание уже завершено — создайте новое")
    _check_window(body)
    old = _window_text(h.date_from, h.date_to, h.time_from, h.time_to)
    new = _window_text(body.date_from, body.date_to, body.time_from, body.time_to)
    h.date_from, h.date_to, h.time_from, h.time_to = body.date_from, body.date_to, body.time_from, body.time_to
    h.last_error, h.error_streak = None, 0
    if old != new:
        session.add(SlotHuntEvent(hunt_id=h.id, kind="edited", message=f"Цель изменена: {old} → {new}"))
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
    if body.status == "active":
        h.error_streak, h.status_reason = 0, None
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

