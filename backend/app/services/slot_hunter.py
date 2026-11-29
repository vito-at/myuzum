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
from datetime import UTC, date, datetime, time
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


async def run_hunt(session: AsyncSession, hunt: SlotHunt, provider: CabinetSlotProvider,
                   now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    today: date = now.astimezone(get_settings().tz).date()
    inv = await session.get(FboInvoice, hunt.invoice_id)

    if inv is None:
        hunt.status, hunt.status_reason = "failed", "Поставка не найдена"
        return
    if hunt.date_to < today:
        hunt.status, hunt.status_reason = "failed", "Окно дат уже прошло, подходящий слот не появился"
        _event(session, hunt, "failed", hunt.status_reason)
        return
    if inv.remaining_updates is not None and inv.remaining_updates <= 0:
        hunt.status = "failed"
        hunt.status_reason = "Uzum больше не разрешает менять эту поставку (лимит изменений исчерпан)"
        _event(session, hunt, "failed", hunt.status_reason)
        return
    if inv.slot_from and inv.slot_to and slot_matches(Slot(inv.slot_from, inv.slot_to), hunt):
        hunt.status, hunt.status_reason = "done", f"Текущий слот уже подходит: {_fmt(inv.slot_from)}"
        hunt.booked_from, hunt.booked_to = inv.slot_from, inv.slot_to
        _event(session, hunt, "done", hunt.status_reason)
        return

    hunt.checks += 1
    hunt.last_checked_at = now
    try:
        slots = await provider.list_slots(inv)
    except ProviderNotReady as e:
        hunt.last_error = str(e)
        return
    except Exception as e:  # noqa: BLE001
        msg = f"Ошибка получения слотов: {type(e).__name__}: {e}"[:1000]
        if hunt.last_error != msg:
            _event(session, hunt, "error", msg)
        hunt.last_error = msg
        return
    hunt.last_error = None

    chosen = choose_slot(slots, hunt, (inv.slot_from, inv.slot_to))
    if chosen is None:
        return

    end_hhmm = f"{chosen.end.astimezone(get_settings().tz):%H:%M}"
    _event(session, hunt, "slot_seen", f"Появился слот {_fmt(chosen.start)}–{end_hhmm}, переношу поставку")
    try:
        await provider.change_slot(inv, chosen)
    except Exception as e:  # noqa: BLE001 — слот мог успеть занять кто-то другой, продолжаем охоту
        hunt.last_error = f"Не удалось перенести: {type(e).__name__}: {e}"[:1000]
        _event(session, hunt, "error", hunt.last_error)
        return

    old = _fmt(inv.slot_from) if inv.slot_from else "—"
    inv.slot_from, inv.slot_to, inv.slot_status = chosen.start, chosen.end, "RESERVED"
    if inv.remaining_updates is not None:
        inv.remaining_updates -= 1
    hunt.status = "done"
    hunt.booked_from, hunt.booked_to = chosen.start, chosen.end
    number = inv.invoice_number or inv.uzum_invoice_id
    hunt.status_reason = f"Поставка №{number} перенесена: {old} → {_fmt(chosen.start)}"
    _event(session, hunt, "booked", hunt.status_reason)


async def run_active_hunts(session: AsyncSession) -> int:
    hunts = (await session.scalars(select(SlotHunt).where(SlotHunt.status == "active").order_by(SlotHunt.id))).all()
    providers: dict[int, CabinetSlotProvider] = {}
    for hunt in hunts:
        provider = providers.setdefault(hunt.org_id, get_provider(hunt.org_id))
        await run_hunt(session, hunt, provider)
        await session.commit()
    return len(hunts)
