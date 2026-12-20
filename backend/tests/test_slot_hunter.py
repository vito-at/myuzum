"""Охота за слотами FBO: выбор слота, перенос, лимиты, API."""
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx
from sqlalchemy import select

from app.cli import create_owner
from app.main import app
from app.models import ApiKey, FboInvoice, SlotHunt, SlotHuntEvent
from app.services import slot_hunter
from app.services.slot_hunter import Slot, choose_slot, run_active_hunts, slot_matches
from app.sync.service import sync_key
from tests.fake_uzum import FakeUzum

TZ = ZoneInfo("Asia/Tashkent")


def t(d: date, hh: int, mm: int = 0) -> datetime:
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=TZ).astimezone(UTC)


def test_slot_matching_window():
    d = date(2026, 12, 5)
    h = SlotHunt(date_from=d, date_to=d + timedelta(days=2), time_from="09:00", time_to="14:00")
    assert slot_matches(Slot(t(d, 9), t(d, 10)), h)
    assert slot_matches(Slot(t(d, 13), t(d, 14)), h)
    assert not slot_matches(Slot(t(d, 8), t(d, 9)), h)          # раньше окна
    assert not slot_matches(Slot(t(d, 13, 30), t(d, 14, 30)), h)  # заканчивается после 14:00
    assert not slot_matches(Slot(t(d + timedelta(days=3), 10), t(d + timedelta(days=3), 11)), h)
    h2 = SlotHunt(date_from=d, date_to=d)
    assert slot_matches(Slot(t(d, 23), t(d + timedelta(days=1), 0)), h2)


def test_choose_earliest_not_current():
    d = date(2026, 12, 5)
    h = SlotHunt(date_from=d, date_to=d + timedelta(days=1))
    cur = Slot(t(d, 9), t(d, 10))
    slots = [Slot(t(d + timedelta(days=1), 11), t(d + timedelta(days=1), 12)), cur, Slot(t(d, 15), t(d, 16))]
    assert choose_slot(slots, h, (cur.start, cur.end)).start == t(d, 15)
    assert choose_slot([cur], h, (cur.start, cur.end)) is None


class FakeProvider:
    def __init__(self):
        self.slots: list[Slot] = []
        self.changed: list[tuple[int, Slot]] = []
        self.fail_change = False

    async def list_slots(self, invoice):
        return list(self.slots)

    async def change_slot(self, invoice, slot):
        if self.fail_change:
            raise RuntimeError("seller-order-23 Таймслот недоступен")
        self.changed.append((invoice.uzum_invoice_id, slot))


@pytest.fixture
async def setup(session):
    fake = FakeUzum()
    with respx.mock(assert_all_called=False) as router:
        router.route(host="test").pass_through()
        fake.install(router)
        await create_owner("Pixelon", "owner", "owner-pass-1", "")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
            r = await c.post("/api/auth/login", json={"login": "owner", "password": "owner-pass-1"})
            assert r.status_code == 200
            assert (await c.post("/api/api-keys", json={"token": "GOOD-KEY"})).status_code == 200
            key = await session.scalar(select(ApiKey))
            await sync_key(session, key, steps=("shops", "fbo_invoices"))
            yield c, fake
    slot_hunter.set_provider_factory(lambda org_id: slot_hunter._NotConfigured())


async def test_fbo_invoices_synced(setup, session):
    c, fake = setup
    invs = (await c.get("/api/fbo/invoices")).json()
    assert len(invs) == 1
    inv = invs[0]
    assert inv["invoice_number"] == "110003001" and inv["remaining_updates"] == 3
    assert inv["stock_title"] == "Склад Ташкент" and inv["slot_from"]


async def test_hunt_flow(setup, session):
    c, fake = setup
    inv = (await c.get("/api/fbo/invoices")).json()[0]
    today = datetime.now(TZ).date()
    target = today + timedelta(days=2)
    r = await c.post("/api/slot-hunts", json={"invoice_id": inv["id"], "date_from": str(target),
                                              "date_to": str(target), "time_from": "09:00", "time_to": "13:00"})
    assert r.status_code == 200, r.text
    hunt_id = r.json()["id"]

    # 1) кабинет не подключён — задание активно и показывает причину
    await run_active_hunts(session)
    h = await session.get(SlotHunt, hunt_id)
    await session.refresh(h)
    assert h.status == "active" and "не настроено" in h.last_error
    assert (await c.get("/api/slot-hunts/provider")).json()["configured"] is False

    provider = FakeProvider()
    slot_hunter.set_provider_factory(lambda org_id: provider)

    # 2) подходящих слотов нет
    d4 = today + timedelta(days=4)
    provider.slots = [Slot(t(target, 15), t(target, 16)), Slot(t(d4, 10), t(d4, 11))]
    await run_active_hunts(session)
    await session.refresh(h)
    assert h.status == "active" and h.last_error is None and h.checks == 2 and not provider.changed

    # 3) слот появился, но его успели занять — продолжаем охоту
    provider.slots.append(Slot(t(target, 11), t(target, 12), slot_id="abc"))
    provider.fail_change = True
    await run_active_hunts(session)
    await session.refresh(h)
    assert h.status == "active" and "недоступен" in h.last_error

    # 4) снова появился — переносим
    provider.fail_change = False
    await run_active_hunts(session)
    await session.refresh(h)
    assert h.status == "done" and h.booked_from == t(target, 11)
    assert provider.changed[-1][0] == 3001 and provider.changed[-1][1].slot_id == "abc"
    fi = await session.get(FboInvoice, inv["id"])
    await session.refresh(fi)
    assert fi.slot_from == t(target, 11) and fi.remaining_updates == 2
    kinds = [e.kind for e in (await session.scalars(
        select(SlotHuntEvent).where(SlotHuntEvent.hunt_id == hunt_id).order_by(SlotHuntEvent.id))).all()]
    assert kinds == ["created", "slot_seen", "error", "slot_seen", "booked"]

    # 5) завершённое задание больше не трогаем
    await run_active_hunts(session)
    assert len(provider.changed) == 1
    events = (await c.get(f"/api/slot-hunts/{hunt_id}/events")).json()
    assert events[0]["kind"] == "booked" and "перенесена" in events[0]["message"]


async def test_hunt_limits_and_validation(setup, session):
    c, fake = setup
    inv = (await c.get("/api/fbo/invoices")).json()[0]
    today = datetime.now(TZ).date()
    bad = await c.post("/api/slot-hunts", json={"invoice_id": inv["id"], "date_from": str(today + timedelta(days=3)),
                                                "date_to": str(today), "time_from": "9:00"})
    assert bad.status_code == 422
    bad = await c.post("/api/slot-hunts", json={"invoice_id": inv["id"], "date_from": str(today + timedelta(days=3)),
                                                "date_to": str(today)})
    assert bad.status_code == 400

    # текущий слот (через 5 дней, 10:00) уже подходит — задание сразу выполнено без изменений
    d5 = datetime.fromisoformat(inv["slot_from"].replace("Z", "+00:00")).astimezone(TZ).date()
    r = await c.post("/api/slot-hunts", json={"invoice_id": inv["id"], "date_from": str(d5), "date_to": str(d5)})
    provider = FakeProvider()
    slot_hunter.set_provider_factory(lambda org_id: provider)
    await run_active_hunts(session)
    h = await session.get(SlotHunt, r.json()["id"])
    await session.refresh(h)
    assert h.status == "done" and "уже подходит" in h.status_reason and not provider.changed

    # лимит изменений исчерпан
    fi = await session.get(FboInvoice, inv["id"])
    fi.remaining_updates = 0
    await session.commit()
    r = await c.post("/api/slot-hunts", json={"invoice_id": inv["id"], "date_from": str(today), "date_to": str(today)})
    assert r.status_code == 400 and "лимит" in r.json()["detail"]

    # новое задание заменяет старое; пауза/отмена
    fi.remaining_updates = 3
    await session.commit()
    body = {"invoice_id": inv["id"], "date_from": str(today), "date_to": str(today)}
    a = (await c.post("/api/slot-hunts", json=body)).json()
    b = (await c.post("/api/slot-hunts", json={**body, "date_to": str(today + timedelta(days=1))})).json()
    hunts = {x["id"]: x for x in (await c.get("/api/slot-hunts")).json()}
    assert hunts[a["id"]]["status"] == "cancelled" and hunts[b["id"]]["status"] == "active"
    assert (await c.patch(f"/api/slot-hunts/{b['id']}", json={"status": "paused"})).json()["status"] == "paused"
    assert (await c.patch(f"/api/slot-hunts/{b['id']}", json={"status": "done"})).status_code == 400


async def test_locked_supplies_cannot_be_hunted(setup, session):
    c, fake = setup
    inv = (await c.get("/api/fbo/invoices")).json()[0]
    assert inv["blocked_reason"] is None
    today = datetime.now(TZ).date()
    body = {"invoice_id": inv["id"], "date_from": str(today), "date_to": str(today + timedelta(days=3))}
    hunt = (await c.post("/api/slot-hunts", json=body)).json()

    fi = await session.get(FboInvoice, inv["id"])
    fi.status = "ACCEPTED"  # поставку приняли на складе
    await session.commit()
    listed = (await c.get("/api/fbo/invoices")).json()[0]
    assert "принята" in listed["blocked_reason"]
    r = await c.post("/api/slot-hunts", json=body)
    assert r.status_code == 400 and "принята" in r.json()["detail"]

    # уже запущенное задание закрывается при следующей проверке
    await run_active_hunts(session)
    h = await session.get(SlotHunt, hunt["id"])
    await session.refresh(h)
    assert h.status == "failed" and "принята" in h.status_reason

    # просроченный слот тоже блокирует
    fi.status = "CREATED"
    fi.slot_from = datetime.now(TZ) - timedelta(days=3)
    fi.slot_to = fi.slot_from + timedelta(hours=1)
    await session.commit()
    assert "прошёл" in (await c.get("/api/fbo/invoices")).json()[0]["blocked_reason"]


async def test_refresh_invoices_closes_cancelled(setup, session):
    c, fake = setup
    inv = (await c.get("/api/fbo/invoices")).json()[0]
    today = datetime.now(TZ).date()
    hunt = (await c.post("/api/slot-hunts", json={"invoice_id": inv["id"], "date_from": str(today),
                                                  "date_to": str(today + timedelta(days=3))})).json()
    # продавец отменил поставку в кабинете
    fake.fbo_invoices[1001][0]["status"] = "CANCELED"
    fake.fbo_invoices[1001][0]["invoiceStatus"] = {"value": "CANCELED", "text": "Отменена"}
    with respx.mock(assert_all_called=False) as r:
        r.route(host="test").pass_through()
        fake.install(r)
        res = await c.post("/api/fbo/invoices/refresh")
    assert res.status_code == 200 and res.json()["updated"] == 1
    listed = (await c.get("/api/fbo/invoices")).json()[0]
    assert listed["status"] == "CANCELED" and listed["blocked_reason"]
    h = await session.get(SlotHunt, hunt["id"])
    await session.refresh(h)
    assert h.status == "failed" and "отменена" in h.status_reason


async def test_edit_hunt_window(setup, session):
    c, fake = setup
    inv = (await c.get("/api/fbo/invoices")).json()[0]
    today = datetime.now(TZ).date()
    hunt = (await c.post("/api/slot-hunts", json={"invoice_id": inv["id"], "date_from": str(today),
                                                  "date_to": str(today + timedelta(days=1))})).json()
    new = {"date_from": str(today + timedelta(days=2)), "date_to": str(today + timedelta(days=4)),
           "time_from": "09:00", "time_to": "13:00"}
    r = await c.put(f"/api/slot-hunts/{hunt['id']}", json=new)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == hunt["id"] and r.json()["status"] == "active"
    assert r.json()["date_from"] == new["date_from"] and r.json()["time_to"] == "13:00"
    events = (await c.get(f"/api/slot-hunts/{hunt['id']}/events")).json()
    assert events[0]["kind"] == "edited" and "→" in events[0]["message"]

    bad = await c.put(f"/api/slot-hunts/{hunt['id']}", json={**new, "date_to": str(today)})
    assert bad.status_code == 400
    # на паузе — можно; завершённое — нельзя
    await c.patch(f"/api/slot-hunts/{hunt['id']}", json={"status": "paused"})
    assert (await c.put(f"/api/slot-hunts/{hunt['id']}", json=new)).json()["status"] == "paused"
    await c.patch(f"/api/slot-hunts/{hunt['id']}", json={"status": "cancelled"})
    assert (await c.put(f"/api/slot-hunts/{hunt['id']}", json=new)).status_code == 400
