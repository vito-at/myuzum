"""API для расширения Chrome «робот слотов».

Кабинет продавца Uzum закрыт Cloudflare от запросов с серверов, поэтому слоты FBO смотрит и меняет
расширение в браузере продавца — от имени его обычного входа в кабинет. Сервер хранит задания,
выбирает слот (окно дат, лимит изменений) и ведёт журнал.

Авторизация расширения — заголовок X-Extension-Key (ключ создаётся владельцем в «Настройках»).
"""
import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.deps import OwnerDep, SessionDep
from app.models import ExtensionClient, FboInvoice, Shop, SlotHunt, SlotHuntEvent
from app.services.slot_hunter import (
    Slot,
    allowed_intervals,
    display_number,
    pick_slot,
    precheck,
    record_booked,
    record_change_failed,
    slot_matches,
)

router = APIRouter(prefix="/api", tags=["extension"])

ONLINE_SECONDS = 120
POLL_SECONDS = 30
FAST_POLL_SECONDS = 3  # внутри прохода расширение проверяет слоты так часто (при ошибках само замедляется)
ERROR_STREAK_PAUSE = 60  # ≈10 минут одинаковых ошибок кабинета → пауза задания


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def _from_ms(v: int) -> datetime:
    return datetime.fromtimestamp(v / 1000, UTC)


def _ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


async def extension_state(session: AsyncSession, org_id: int) -> dict:
    ext = await session.scalar(select(ExtensionClient).where(ExtensionClient.org_id == org_id))
    if ext is None:
        return {"exists": False, "online": False, "configured": False,
                "message": "Расширение «робот слотов» не установлено"}
    online = bool(ext.last_seen_at and ext.last_seen_at > datetime.now(UTC) - timedelta(seconds=ONLINE_SECONDS))
    if not online:
        msg = "Расширение не на связи: откройте Chrome на компьютере с установленным расширением"
    elif not ext.tab_open:
        msg = "Откройте в Chrome вкладку seller.uzum.uz"
    elif not ext.token_ok:
        msg = "Обновите вкладку seller.uzum.uz (F5) или войдите в кабинет заново"
    else:
        msg = ext.message or "Работает"
    return {"exists": True, "online": online, "configured": online and ext.tab_open and ext.token_ok,
            "key_hint": ext.key_hint, "version": ext.version, "last_seen_at": ext.last_seen_at,
            "tab_open": ext.tab_open, "token_ok": ext.token_ok, "message": msg, "learned": ext.learned or {}}


# ------------------------------------------------------------------ управление ключом (владелец)


@router.get("/extension")
async def get_extension(owner: OwnerDep, session: SessionDep):
    return await extension_state(session, owner.org_id)


@router.post("/extension/key")
async def create_key(owner: OwnerDep, session: SessionDep):
    key = "pxl_" + secrets.token_urlsafe(32)
    ext = await session.scalar(select(ExtensionClient).where(ExtensionClient.org_id == owner.org_id))
    if ext is None:
        ext = ExtensionClient(org_id=owner.org_id, key_hash="")
        session.add(ext)
    ext.key_hash, ext.key_hint, ext.last_seen_at = _hash(key), key[-4:], None
    await session.commit()
    return {"key": key}


@router.delete("/extension")
async def delete_extension(owner: OwnerDep, session: SessionDep):
    ext = await session.scalar(select(ExtensionClient).where(ExtensionClient.org_id == owner.org_id))
    if ext:
        await session.delete(ext)
        await session.commit()
    return {"ok": True}


# ------------------------------------------------------------------ вызовы расширения


async def extension_client(session: SessionDep,
                           x_extension_key: Annotated[str | None, Header()] = None) -> ExtensionClient:
    ext = await session.scalar(select(ExtensionClient).where(
        ExtensionClient.key_hash == _hash(x_extension_key or "")))
    if not x_extension_key or ext is None:
        raise HTTPException(401, "Неверный ключ расширения — создайте новый в «Настройках»")
    ext.last_seen_at = datetime.now(UTC)
    return ext


ExtDep = Annotated[ExtensionClient, Depends(extension_client)]


class HeartbeatIn(BaseModel):
    version: str | None = None
    token_ok: bool = False
    tab_open: bool = False
    message: str | None = None


@router.post("/ext/heartbeat")
async def heartbeat(body: HeartbeatIn, ext: ExtDep, session: SessionDep):
    ext.version, ext.token_ok, ext.tab_open = body.version, body.token_ok, body.tab_open
    ext.message = (body.message or None) and body.message[:500]
    await session.commit()
    return {"ok": True, "poll_seconds": POLL_SECONDS}


async def _hunt(session: AsyncSession, ext: ExtensionClient, hunt_id: int) -> SlotHunt:
    hunt = await session.get(SlotHunt, hunt_id)
    if not hunt or hunt.org_id != ext.org_id:
        raise HTTPException(404, "Задание не найдено")
    return hunt


@router.get("/ext/hunts")
async def ext_hunts(ext: ExtDep, session: SessionDep):
    """Активные задания с данными, нужными для запросов к кабинету."""
    hunts = (await session.scalars(select(SlotHunt).where(
        SlotHunt.org_id == ext.org_id, SlotHunt.status == "active").order_by(SlotHunt.id))).all()
    out = []
    for hunt in hunts:
        inv = await precheck(session, hunt)
        if inv is None:
            continue
        shop = await session.get(Shop, inv.shop_id)
        stock = (inv.raw or {}).get("stock") or {}
        if stock.get("id") is None:
            hunt.last_error = "У поставки нет данных о складе — дождитесь синхронизации поставок"
            continue
        out.append({"hunt_id": hunt.id, "uzum_shop_id": shop.uzum_shop_id, "uzum_invoice_id": inv.uzum_invoice_id,
                    "invoice_number": display_number(inv), "stock_id": int(stock["id"]),
                    "pool_source": stock.get("poolSource") or "FULLFILMENT",
                    # окно задания: расширение само решает и бронирует сразу, без лишнего круга до сервера
                    "allowed": [[_ms(a), _ms(b), _ms(c)] for a, b, c in allowed_intervals(hunt)],
                    "current_from": _ms(inv.slot_from) if inv.slot_from else None})
    await session.commit()
    return {"hunts": out, "poll_seconds": POLL_SECONDS, "fast_poll_seconds": FAST_POLL_SECONDS}


class SlotIn(BaseModel):
    timeFrom: int
    timeTo: int


class SlotsIn(BaseModel):
    slots: list[SlotIn] = []
    error: str | None = None
    # данные поставки прямо из кабинета (точнее официального API)
    remaining_updates: int | None = None
    current_from: int | None = None
    current_to: int | None = None


@router.post("/ext/hunts/{hunt_id}/slots")
async def ext_slots(hunt_id: int, body: SlotsIn, ext: ExtDep, session: SessionDep):
    """Расширение сообщает свободные слоты; сервер отвечает, на какой переносить (или ни на какой)."""
    hunt = await _hunt(session, ext, hunt_id)
    if hunt.status != "active":
        await session.commit()
        return {"book": None, "closed": True}
    inv = await session.get(FboInvoice, hunt.invoice_id)
    if inv is not None:
        if body.remaining_updates is not None:
            inv.remaining_updates = body.remaining_updates
        if body.current_from and body.current_to:
            inv.slot_from, inv.slot_to = _from_ms(body.current_from), _from_ms(body.current_to)
    inv = await precheck(session, hunt)
    if inv is None:
        await session.commit()
        return {"book": None, "closed": True}
    if body.error:
        msg = f"Кабинет: {body.error}"[:1000]
        hunt.checks += 1
        hunt.last_checked_at = datetime.now(UTC)
        hunt.error_streak = hunt.error_streak + 1 if hunt.last_error == msg else 1
        hunt.last_error = msg
        if hunt.error_streak >= ERROR_STREAK_PAUSE:
            hunt.status = "paused"
            hunt.status_reason = ("Кабинет Uzum раз за разом отклоняет запрос слотов. Откройте в кабинете смену даты "
                                  "у этой поставки (робот перенимет формат запроса), затем нажмите «Возобновить».")
            session.add(SlotHuntEvent(hunt_id=hunt.id, kind="paused", message=f"{hunt.status_reason} Ошибка: {msg}"))
            await session.commit()
            return {"book": None, "closed": True}
        await session.commit()
        return {"book": None}
    hunt.error_streak = 0
    _remember_seen(session, hunt, body.slots)
    slots = [Slot(_from_ms(s.timeFrom), _from_ms(s.timeTo)) for s in body.slots]
    chosen = pick_slot(session, hunt, inv, slots)
    await session.commit()
    if chosen is None:
        return {"book": None}
    return {"book": {"timeFrom": _ms(chosen.start), "timeTo": _ms(chosen.end)}}


def _remember_seen(session: AsyncSession, hunt: SlotHunt, slots: list[SlotIn]) -> None:
    """Запомнить, что кабинет показал роботу; при изменении — запись в журнал (видно, когда освобождаются слоты)."""
    pairs = sorted([s.timeFrom, s.timeTo] for s in slots)
    prev = (hunt.last_seen or {}).get("slots")
    hunt.last_seen = {"at": datetime.now(UTC).isoformat(), "count": len(pairs), "slots": pairs[:10]}
    if prev is not None and prev == pairs[:10]:
        return
    if not pairs:
        msg = "Кабинет не показывает свободных слотов"
    else:
        tz = get_settings().tz
        first = ", ".join(f"{_from_ms(a).astimezone(tz):%d.%m.%Y %H:%M}–{_from_ms(b).astimezone(tz):%H:%M}"
                          for a, b in pairs[:3])
        msg = f"Кабинет показывает свободные слоты: {first}" + (f" и ещё {len(pairs) - 3}" if len(pairs) > 3 else "")
    session.add(SlotHuntEvent(hunt_id=hunt.id, kind="slots_seen", message=msg))


class LearnedIn(BaseModel):
    shop_id: int
    kind: str
    path: str
    body: dict


@router.post("/ext/learned")
async def ext_learned(body: LearnedIn, ext: ExtDep, session: SessionDep):
    """Расширение подсмотрело, как сам кабинет запрашивает/меняет слоты, — сохраняем для отображения и разбора."""
    if body.kind not in ("get", "set") or "time-slot" not in body.path or len(str(body.body)) > 4000:
        raise HTTPException(400, "Неожиданный формат")
    learned = dict(ext.learned or {})
    learned[f"{body.shop_id}|{body.kind}"] = {"path": body.path, "body": body.body,
                                               "at": datetime.now(UTC).isoformat()}
    ext.learned = learned
    await session.commit()
    return {"ok": True}


class ResultIn(BaseModel):
    ok: bool
    timeFrom: int | None = None
    timeTo: int | None = None
    remainingUpdates: int | None = None
    error: str | None = None


@router.post("/ext/hunts/{hunt_id}/result")
async def ext_result(hunt_id: int, body: ResultIn, ext: ExtDep, session: SessionDep):
    """Итог переноса: кабинет подтвердил новый слот или вернул ошибку (слот заняли — охота продолжается)."""
    hunt = await _hunt(session, ext, hunt_id)
    inv = await session.get(FboInvoice, hunt.invoice_id)
    if hunt.status != "active" or inv is None:
        await session.commit()
        return {"ok": True}
    if not body.ok or body.timeFrom is None or body.timeTo is None:
        record_change_failed(session, hunt, body.error or "кабинет не подтвердил перенос")
        await session.commit()
        return {"ok": True}
    slot = Slot(_from_ms(body.timeFrom), _from_ms(body.timeTo))
    if not slot_matches(slot, hunt):
        record_change_failed(session, hunt, "кабинет поставил слот вне выбранного окна — проверьте поставку вручную")
        await session.commit()
        return {"ok": True}
    record_booked(session, hunt, inv, slot, remaining_updates=body.remainingUpdates)
    await session.commit()
    return {"ok": True}
