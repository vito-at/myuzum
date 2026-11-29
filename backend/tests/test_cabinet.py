"""Адаптер кабинета Uzum: форматы запросов/ответов взяты из записи браузера (29.11.2026)."""
import json
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
import respx
from sqlalchemy import select

from app.models import CabinetSession, FboInvoice, SlotHunt
from app.services import slot_hunter
from app.services.slot_hunter import Slot, run_active_hunts
from app.uzum.cabinet import CabinetAuthError, CabinetClient, CabinetError, CabinetProvider, token_expiry
from tests.test_slot_hunter import setup  # noqa: F401 — фикстура

API = "https://api-seller.uzum.uz/api"
TZ = ZoneInfo("Asia/Tashkent")


def ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def day_slot(d: date) -> tuple[int, int]:
    start = datetime(d.year, d.month, d.day, 9, tzinfo=TZ)
    return ms(start), ms(start + timedelta(hours=12))


def invoice_payload(inv_id: int, t_from: int, t_to: int, remaining: int) -> dict:
    return {"id": inv_id, "invoiceNumber": 1100042777416, "remainingAmountOfUpdates": remaining,
            "timeSlotReservation": {"id": 1, "status": "RESERVED", "timeFrom": t_from, "timeTo": t_to,
                                    "timeSlots": [{"timeFrom": t_from, "timeTo": t_to}]},
            "stock": {"id": 34, "poolSource": "FULLFILMENT"}}


def test_token_expiry():
    now = datetime(2026, 11, 30, tzinfo=UTC)
    assert token_expiry({"exp": 2600000}, now) == now + timedelta(seconds=2600000)
    assert token_expiry({"exp": 1798776000}, now).year == 2027
    assert token_expiry({}, now) is None


@respx.mock
async def test_client_requests_match_cabinet():
    d = date(2027, 1, 1)
    t_from, t_to = day_slot(d)
    get = respx.post(f"{API}/seller/shop/31557/v2/invoice/time-slot/get").mock(return_value=httpx.Response(
        200, json={"payload": {"timeSlots": [{"timeFrom": t_from, "timeTo": t_to}]}, "timestamp": "x"}))
    st = respx.post(f"{API}/seller/shop/31557/v2/invoice/time-slot/set").mock(return_value=httpx.Response(
        200, json={"payload": [invoice_payload(4277741, t_from, t_to, 1)]}))
    async with CabinetClient("TOKEN-abc") as c:
        slots = await c.get_slots(31557, 4277741, "FULLFILMENT")
        assert slots[0].start == datetime.fromtimestamp(t_from / 1000, UTC)
        await c.set_slot(31557, 4277741, 34, "FULLFILMENT", slots[0])
    req = get.calls.last.request
    assert req.headers["Authorization"] == "Bearer TOKEN-abc"
    body = json.loads(req.content)
    assert body["invoiceIds"] == [4277741] and body["poolSource"] == "FULLFILMENT" and body["timeFrom"] > 0
    assert json.loads(st.calls.last.request.content) == {
        "timeFrom": t_from, "invoiceIds": [4277741], "stockId": 34, "poolSource": "FULLFILMENT"}


@respx.mock
async def test_client_errors():
    respx.post(f"{API}/seller/shop/1/v2/invoice/time-slot/get").mock(return_value=httpx.Response(401))
    respx.post(f"{API}/seller/shop/2/v2/invoice/time-slot/set").mock(return_value=httpx.Response(
        200, json={"payload": [invoice_payload(5, 1, 2, 1)]}))  # кабинет вернул другой слот
    async with CabinetClient("T") as c:
        with pytest.raises(CabinetAuthError):
            await c.get_slots(1, 5, "FULLFILMENT")
        with pytest.raises(CabinetError):
            await c.set_slot(2, 5, 34, "FULLFILMENT", Slot(datetime(2027, 1, 1, tzinfo=UTC),
                                                           datetime(2027, 1, 2, tzinfo=UTC)))


async def test_cabinet_session_and_hunt_via_cabinet(setup, session):  # noqa: F811
    c, fake = setup
    today = datetime.now(TZ).date()
    target = today + timedelta(days=2)
    t_from, t_to = day_slot(target)

    with respx.mock(assert_all_called=False) as r:
        r.route(host="test").pass_through()
        good = "Bearer CABINET-TOKEN-1234567890"
        r.get(f"{API}/seller/shop/").mock(side_effect=lambda req: httpx.Response(
            200, json=[{"id": 31557, "shopTitle": "All Store"}, {"id": 136293, "shopTitle": "Pixelon"}])
            if req.headers.get("Authorization") == good else httpx.Response(401))
        r.get(f"{API}/seller/account").mock(return_value=httpx.Response(200, json={"name": "Робот"}))
        bad = await c.put("/api/cabinet-session", json={"token": "Bearer WRONG-TOKEN-1234567890"})
        assert bad.status_code == 400
        ok = await c.put("/api/cabinet-session", json={"token": "Bearer CABINET-TOKEN-1234567890"})
        assert ok.status_code == 200, ok.text
        assert ok.json()["configured"] and ok.json()["account_name"] == "Робот · All Store, Pixelon"
        cs = await session.scalar(select(CabinetSession))
        assert "CABINET-TOKEN" not in cs.token_encrypted and cs.expires_at

        inv = (await c.get("/api/fbo/invoices")).json()[0]
        hunt = (await c.post("/api/slot-hunts", json={"invoice_id": inv["id"], "date_from": str(target),
                                                      "date_to": str(target)})).json()
        slot_hunter.set_provider_factory(lambda org_id: CabinetProvider(org_id))
        get = r.post(f"{API}/seller/shop/1001/v2/invoice/time-slot/get").mock(return_value=httpx.Response(
            200, json={"payload": {"timeSlots": [{"timeFrom": t_from, "timeTo": t_to}]}}))
        st = r.post(f"{API}/seller/shop/1001/v2/invoice/time-slot/set").mock(return_value=httpx.Response(
            200, json={"payload": [invoice_payload(3001, t_from, t_to, 2)]}))
        await run_active_hunts(session)

        h = await session.get(SlotHunt, hunt["id"])
        await session.refresh(h)
        assert h.status == "done", (h.last_error, h.status_reason)
        assert get.called and st.called
        assert json.loads(st.calls.last.request.content)["stockId"] == 1  # stock.id из официального API
        assert st.calls.last.request.headers["Authorization"] == "Bearer CABINET-TOKEN-1234567890"

        # токен истёк → задание ждёт, сессия помечена
        fi = await session.get(FboInvoice, inv["id"])
        await session.refresh(fi)
        fi.remaining_updates = 3
        await session.commit()
        d9 = str(today + timedelta(days=9))
        h2 = (await c.post("/api/slot-hunts", json={"invoice_id": inv["id"], "date_from": d9, "date_to": d9})).json()
        get.mock(return_value=httpx.Response(401))
        await run_active_hunts(session)
        h2o = await session.get(SlotHunt, h2["id"])
        await session.refresh(h2o)
        assert h2o.status == "active" and "истёк" in h2o.last_error
        await session.refresh(cs)
        assert cs.status == "expired"
        assert (await c.get("/api/slot-hunts/provider")).json()["configured"] is False
