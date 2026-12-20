"""Охота за тайм-слотами FBO-поставок.

Официальный Seller OpenAPI не умеет показывать свободные слоты FBO и переносить поставку,
поэтому эти два действия выполняет «провайдер кабинета» (CabinetSlotProvider) — адаптер к
внутренним запросам кабинета продавца. Всё остальное (задания, выбор слота, журнал, лимиты)
от провайдера не зависит.

Пока провайдер не настроен, задания остаются активными и показывают причину ожидания.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import FboInvoice, SlotHunt, SlotHuntEvent

log = logging.getLogger("slots")


@dataclass
class Slot:
    start: datetime
    end: datetime
    slot_id: str | None = None
    raw: dict = field(default_factory=dict)


class ProviderNotReady(Exception):
    """Подключение к кабинету не настроено или сессия кабинета истекла."""


class CabinetSlotProvider(Protocol):
    async def list_slots(self, invoice: FboInvoice) -> list[Slot]: ...

    async def change_slot(self, invoice: FboInvoice, slot: Slot) -> None: ...


class _NotConfigured:
    async def list_slots(self, invoice: FboInvoice) -> list[Slot]:
        raise ProviderNotReady("Подключение к кабинету Uzum ещё не настроено — робот ждёт настройки")

    async def change_slot(self, invoice: FboInvoice, slot: Slot) -> None:
        raise ProviderNotReady("Подключение к кабинету Uzum ещё не настроено")


_provider_factory: Callable[[int], CabinetSlotProvider] = lambda org_id: _NotConfigured()  # noqa: E731


def set_provider_factory(factory: Callable[[int], CabinetSlotProvider]) -> None:
    global _provider_factory
    _provider_factory = factory


def get_provider(org_id: int) -> CabinetSlotProvider:
    return _provider_factory(org_id)


# ------------------------------------------------------------------ поставка: номер и можно ли менять

# В этих статусах кабинет менять дату не даёт (поставка принята, отменена или уже на приёмке)
LOCKED_STATUSES = {"ACCEPTED", "CANCELED", "CANCELLED", "ACCEPTANCE_IN_PROGRESS", "ARCHIVED"}


def display_number(inv: FboInvoice) -> str:
    """Номер, как его показывает кабинет: 11000 + ID поставки (API добавляет ещё контрольную цифру)."""
    return f"11000{inv.uzum_invoice_id}"


def change_blocker(inv: FboInvoice, now: datetime | None = None) -> str | None:
    """Почему у поставки нельзя ловить слот (None — можно)."""
    if (inv.status or "").upper() in LOCKED_STATUSES:
        return "Поставка уже принята или отменена — менять её дату нельзя"
    if inv.remaining_updates is not None and inv.remaining_updates <= 0:
        return "Uzum больше не разрешает менять эту поставку (лимит изменений исчерпан)"
    now = now or datetime.now(UTC)
    if inv.slot_from and inv.slot_to and inv.slot_to < now and inv.slot_status != "CANCELED":
        return "Слот поставки уже прошёл — кабинет не даёт менять дату просроченной поставки"
    return None


# ------------------------------------------------------------------ окно задания для расширения


def allowed_intervals(hunt: SlotHunt) -> list[tuple[datetime, datetime, datetime]]:
    """Окно задания по дням (UTC): (начало не раньше, начало раньше чем, конец не позже) — как в slot_matches."""
    tz = get_settings().tz
    t_from = _parse_hhmm(hunt.time_from) or time(0, 0)
    t_to = _parse_hhmm(hunt.time_to)
    out = []
    d = hunt.date_from
    while d <= hunt.date_to and len(out) < 92:
        start_min = datetime.combine(d, t_from, tz)
        next_midnight = datetime.combine(d + timedelta(days=1), time(0, 0), tz)
        if t_to:
            start_max = end_max = datetime.combine(d, t_to, tz)
        else:
            start_max, end_max = next_midnight, next_midnight + timedelta(days=1)
        out.append((start_min.astimezone(UTC), start_max.astimezone(UTC), end_max.astimezone(UTC)))
        d += timedelta(days=1)
    return out


# ------------------------------------------------------------------ правила выбора


def _parse_hhmm(v: str | None) -> time | None:
    if not v:
        return None
    h, m = v.split(":")
    return time(int(h), int(m))


def slot_matches(slot: Slot, hunt: SlotHunt) -> bool:
    tz = get_settings().tz
    start, end = slot.start.astimezone(tz), slot.end.astimezone(tz)
    if not (hunt.date_from <= start.date() <= hunt.date_to):
        return False
    t_from, t_to = _parse_hhmm(hunt.time_from), _parse_hhmm(hunt.time_to)
    if t_from and start.time() < t_from:
        return False
    if t_to and end > datetime.combine(start.date(), t_to, tz):
        return False
    return True


def choose_slot(slots: list[Slot], hunt: SlotHunt, current: tuple[datetime | None, datetime | None]) -> Slot | None:
    """Самый ранний подходящий слот, отличный от текущего."""
    cur_from = current[0]
    good = [s for s in slots if slot_matches(s, hunt) and not (cur_from and s.start == cur_from)]
    return min(good, key=lambda s: s.start) if good else None


# ------------------------------------------------------------------ выполнение


def _event(session: AsyncSession, hunt: SlotHunt, kind: str, message: str) -> None:
    session.add(SlotHuntEvent(hunt_id=hunt.id, kind=kind, message=message))
    log.info("hunt %s %s: %s", hunt.id, kind, message)


def _fmt(dt: datetime) -> str:
    return dt.astimezone(get_settings().tz).strftime("%d.%m.%Y %H:%M")


async def precheck(session: AsyncSession, hunt: SlotHunt, now: datetime | None = None) -> FboInvoice | None:
    """Проверки до поиска слотов. Возвращает поставку, если охоту нужно продолжать, иначе закрывает задание."""
    now = now or datetime.now(UTC)
    today: date = now.astimezone(get_settings().tz).date()
    inv = await session.get(FboInvoice, hunt.invoice_id)
    if inv is None:
        hunt.status, hunt.status_reason = "failed", "Поставка не найдена"
        return None
    if hunt.date_to < today:
        hunt.status, hunt.status_reason = "failed", "Окно дат уже прошло, подходящий слот не появился"
        _event(session, hunt, "failed", hunt.status_reason)
        return None
    if blocker := change_blocker(inv, now):
        hunt.status, hunt.status_reason = "failed", blocker
        _event(session, hunt, "failed", hunt.status_reason)
        return None
    if inv.slot_from and inv.slot_to and slot_matches(Slot(inv.slot_from, inv.slot_to), hunt):
        hunt.status, hunt.status_reason = "done", f"Текущий слот уже подходит: {_fmt(inv.slot_from)}"
        hunt.booked_from, hunt.booked_to = inv.slot_from, inv.slot_to
        _event(session, hunt, "done", hunt.status_reason)
        return None
    return inv


def pick_slot(session: AsyncSession, hunt: SlotHunt, inv: FboInvoice, slots: list[Slot],
              now: datetime | None = None) -> Slot | None:
    """Учесть проверку и выбрать слот для переноса (самый ранний подходящий)."""
    hunt.checks += 1
    hunt.last_checked_at = now or datetime.now(UTC)
    hunt.last_error = None
    chosen = choose_slot(slots, hunt, (inv.slot_from, inv.slot_to))
    if chosen is not None:
        end_hhmm = f"{chosen.end.astimezone(get_settings().tz):%H:%M}"
        _event(session, hunt, "slot_seen", f"Появился слот {_fmt(chosen.start)}–{end_hhmm}, переношу поставку")
    return chosen


def record_change_failed(session: AsyncSession, hunt: SlotHunt, message: str) -> None:
    """Перенос не удался (слот успели занять и т.п.) — охота продолжается."""
    hunt.last_error = f"Не удалось перенести: {message}"[:1000]
    _event(session, hunt, "error", hunt.last_error)


def record_booked(session: AsyncSession, hunt: SlotHunt, inv: FboInvoice, slot: Slot,
                  remaining_updates: int | None = None) -> None:
    old = _fmt(inv.slot_from) if inv.slot_from else None
    inv.slot_from, inv.slot_to, inv.slot_status = slot.start, slot.end, "RESERVED"
    if remaining_updates is not None:
        inv.remaining_updates = remaining_updates
    elif inv.remaining_updates is not None:
        inv.remaining_updates -= 1
    hunt.status = "done"
    hunt.booked_from, hunt.booked_to = slot.start, slot.end
    end = slot.end.astimezone(get_settings().tz).strftime("%H:%M")
    hunt.status_reason = (f"Поставка №{display_number(inv)} перенесена: {old} → {_fmt(slot.start)}–{end}" if old
                          else f"Поставка №{display_number(inv)} забронирована на {_fmt(slot.start)}–{end}")
    _event(session, hunt, "booked", hunt.status_reason)


async def run_hunt(session: AsyncSession, hunt: SlotHunt, provider: CabinetSlotProvider,
                   now: datetime | None = None) -> None:
    inv = await precheck(session, hunt, now)
    if inv is None:
        return
    try:
        slots = await provider.list_slots(inv)
    except ProviderNotReady as e:
        hunt.checks += 1
        hunt.last_checked_at = now or datetime.now(UTC)
        hunt.last_error = str(e)
        return
    except Exception as e:  # noqa: BLE001
        msg = f"Ошибка получения слотов: {type(e).__name__}: {e}"[:1000]
        if hunt.last_error != msg:
            _event(session, hunt, "error", msg)
        hunt.checks += 1
        hunt.last_checked_at = now or datetime.now(UTC)
        hunt.last_error = msg
        return

    chosen = pick_slot(session, hunt, inv, slots, now)
    if chosen is None:
        return
    try:
        await provider.change_slot(inv, chosen)
    except Exception as e:  # noqa: BLE001 — слот мог успеть занять кто-то другой, продолжаем охоту
        record_change_failed(session, hunt, f"{type(e).__name__}: {e}")
        return
    record_booked(session, hunt, inv, chosen)


async def expire_hunts(session: AsyncSession) -> None:
    """Серверная часть без доступа к кабинету: закрыть задания с прошедшим окном или исчерпанным лимитом."""
    hunts = (await session.scalars(select(SlotHunt).where(SlotHunt.status == "active"))).all()
    for hunt in hunts:
        await precheck(session, hunt)
    await session.commit()


async def run_active_hunts(session: AsyncSession) -> int:
    hunts = (await session.scalars(select(SlotHunt).where(SlotHunt.status == "active").order_by(SlotHunt.id))).all()
    providers: dict[int, CabinetSlotProvider] = {}
    for hunt in hunts:
        provider = providers.setdefault(hunt.org_id, get_provider(hunt.org_id))
        await run_hunt(session, hunt, provider)
        await session.commit()
    return len(hunts)
