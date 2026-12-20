"""API расширения Chrome «робот слотов»: ключ, задания, слоты, подтверждение переноса."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select

from app.models import ExtensionClient, FboInvoice, SlotHunt, SlotHuntEvent
from tests.test_slot_hunter import setup  # noqa: F401 — фикстура

TZ = ZoneInfo("Asia/Tashkent")


def ms(d, hh):
    return int(datetime(d.year, d.month, d.day, hh, tzinfo=TZ).timestamp() * 1000)


async def test_extension_flow(setup, session):  # noqa: F811
    c, fake = setup
    assert (await c.get("/api/slot-hunts/provider")).json()["configured"] is False

    key = (await c.post("/api/extension/key")).json()["key"]
    assert key.startswith("pxl_")
    ext = await session.scalar(select(ExtensionClient))
    assert key not in ext.key_hash  # хранится только хеш

    H = {"X-Extension-Key": key}
    assert (await c.post("/api/ext/heartbeat", json={}, headers={"X-Extension-Key": "wrong"})).status_code == 401
    r = await c.post("/api/ext/heartbeat", json={"version": "0.1.0", "token_ok": True, "tab_open": False}, headers=H)
    assert r.status_code == 200
    st = (await c.get("/api/slot-hunts/provider")).json()
    assert st["online"] and not st["configured"] and "вкладку" in st["message"]
    await c.post("/api/ext/heartbeat", json={"token_ok": True, "tab_open": True}, headers=H)
    assert (await c.get("/api/slot-hunts/provider")).json()["configured"] is True

    inv = (await c.get("/api/fbo/invoices")).json()[0]
    today = datetime.now(TZ).date()
    target = today + timedelta(days=2)
    hunt = (await c.post("/api/slot-hunts", json={"invoice_id": inv["id"], "date_from": str(target),
                                                  "date_to": str(target)})).json()

    tasks = (await c.get("/api/ext/hunts", headers=H)).json()["hunts"]
    task = tasks[0]
    assert {k: task[k] for k in ("hunt_id", "uzum_shop_id", "uzum_invoice_id", "invoice_number", "stock_id",
                                 "pool_source")} == {"hunt_id": hunt["id"], "uzum_shop_id": 1001,
                                                     "uzum_invoice_id": 3001, "invoice_number": "110003001",
                                                     "stock_id": 1, "pool_source": "FULLFILMENT"}
    # окно для расширения: один день, целиком (00:00 → 00:00 след. дня), конец — до конца следующих суток
    assert len(task["allowed"]) == 1 and task["allowed"][0][0] == ms(target, 0)
    assert task["allowed"][0][1] - task["allowed"][0][0] == 24 * 3600 * 1000 and task["current_from"]

    # слотов в окне нет
    other = today + timedelta(days=4)
    r = await c.post(f"/api/ext/hunts/{hunt['id']}/slots", headers=H,
                     json={"slots": [{"timeFrom": ms(other, 9), "timeTo": ms(other, 21)}]})
    assert r.json() == {"book": None}
    # ошибка кабинета
    r = await c.post(f"/api/ext/hunts/{hunt['id']}/slots", headers=H, json={"error": "HTTP 401"})
    assert r.json() == {"book": None}
    h = await session.get(SlotHunt, hunt["id"])
    await session.refresh(h)
    assert h.checks == 2 and "401" in h.last_error

    # слот появился → сервер говорит, куда переносить
    r = await c.post(f"/api/ext/hunts/{hunt['id']}/slots", headers=H,
                     json={"slots": [{"timeFrom": ms(other, 9), "timeTo": ms(other, 21)},
                                     {"timeFrom": ms(target, 9), "timeTo": ms(target, 21)}]})
    assert r.json() == {"book": {"timeFrom": ms(target, 9), "timeTo": ms(target, 21)}}

    # слот успели занять
    await c.post(f"/api/ext/hunts/{hunt['id']}/result", headers=H, json={"ok": False, "error": "seller-order-23"})
    await session.refresh(h)
    assert h.status == "active" and "seller-order-23" in h.last_error

    # повтор — перенос подтверждён
    await c.post(f"/api/ext/hunts/{hunt['id']}/result", headers=H,
                 json={"ok": True, "timeFrom": ms(target, 9), "timeTo": ms(target, 21)})
    await session.refresh(h)
    assert h.status == "done" and "перенесена" in h.status_reason
    fi = await session.get(FboInvoice, inv["id"])
    await session.refresh(fi)
    assert fi.remaining_updates == 2 and int(fi.slot_from.timestamp() * 1000) == ms(target, 9)
    kinds = [e.kind for e in (await session.scalars(select(SlotHuntEvent).where(
        SlotHuntEvent.hunt_id == hunt["id"]).order_by(SlotHuntEvent.id))).all()]
    # slots_seen — только при изменении того, что показывает кабинет
    assert kinds == ["created", "slots_seen", "slots_seen", "slot_seen", "error", "booked"]
    seen = [e.message for e in (await session.scalars(select(SlotHuntEvent).where(
        SlotHuntEvent.hunt_id == hunt["id"], SlotHuntEvent.kind == "slots_seen").order_by(SlotHuntEvent.id))).all()]
    assert "свободные слоты" in seen[0] and "и ещё" not in seen[0]
    listed = next(x for x in (await c.get("/api/slot-hunts")).json() if x["id"] == hunt["id"])
    assert listed["last_seen"]["count"] == 2
    assert (await c.get("/api/ext/hunts", headers=H)).json()["hunts"] == []

    # чужое задание недоступно; лимит изменений закрывает задание
    assert (await c.post("/api/ext/hunts/999/slots", headers=H, json={"slots": []})).status_code == 404
    fi.remaining_updates = 1
    await session.commit()
    h2 = (await c.post("/api/slot-hunts", json={"invoice_id": inv["id"], "date_from": str(other),
                                                "date_to": str(other)})).json()
    fi.remaining_updates = 0
    await session.commit()
    assert (await c.get("/api/ext/hunts", headers=H)).json()["hunts"] == []
    h2o = await session.get(SlotHunt, h2["id"])
    await session.refresh(h2o)
    assert h2o.status == "failed" and "лимит" in h2o.status_reason

    # слот вне окна от кабинета не засчитывается
    fi.remaining_updates = 3
    await session.commit()
    h3 = (await c.post("/api/slot-hunts", json={"invoice_id": inv["id"], "date_from": str(other),
                                                "date_to": str(other)})).json()
    await c.post(f"/api/ext/hunts/{h3['id']}/result", headers=H,
                 json={"ok": True, "timeFrom": ms(target, 9), "timeTo": ms(target, 21)})
    h3o = await session.get(SlotHunt, h3["id"])
    await session.refresh(h3o)
    assert h3o.status == "active" and "вне выбранного окна" in h3o.last_error


async def test_cabinet_limits_and_error_streak(setup, session):  # noqa: F811
    c, fake = setup
    key = (await c.post("/api/extension/key")).json()["key"]
    H = {"X-Extension-Key": key}
    inv = (await c.get("/api/fbo/invoices")).json()[0]
    today = datetime.now(TZ).date()
    d = str(today + timedelta(days=2))

    # кабинет говорит: изменений не осталось (официальный API показывал 3) → задание закрыто
    h1 = (await c.post("/api/slot-hunts", json={"invoice_id": inv["id"], "date_from": d, "date_to": d})).json()
    r = await c.post(f"/api/ext/hunts/{h1['id']}/slots", headers=H, json={"slots": [], "remaining_updates": 0})
    assert r.json() == {"book": None, "closed": True}
    h = await session.get(SlotHunt, h1["id"])
    await session.refresh(h)
    assert h.status == "failed" and "лимит" in h.status_reason
    fi = await session.get(FboInvoice, inv["id"])
    await session.refresh(fi)
    assert fi.remaining_updates == 0

    # одна и та же ошибка 60 раз подряд (≈10 минут) → пауза; «Возобновить» сбрасывает счётчик
    fi.remaining_updates = 2
    await session.commit()
    h2 = (await c.post("/api/slot-hunts", json={"invoice_id": inv["id"], "date_from": d, "date_to": d})).json()
    err = 'HTTP 400 {"code":"validation-failed-001"}'
    for _ in range(59):
        await c.post(f"/api/ext/hunts/{h2['id']}/slots", headers=H, json={"error": err})
    h = await session.get(SlotHunt, h2["id"])
    await session.refresh(h)
    assert h.status == "active" and h.error_streak == 59
    r = await c.post(f"/api/ext/hunts/{h2['id']}/slots", headers=H, json={"error": err})
    assert r.json() == {"book": None, "closed": True}
    await session.refresh(h)
    assert h.status == "paused" and "отклоняет" in h.status_reason
    assert (await c.get("/api/ext/hunts", headers=H)).json()["hunts"] == []
    assert (await c.patch(f"/api/slot-hunts/{h2['id']}", json={"status": "active"})).status_code == 200
    await session.refresh(h)
    assert h.status == "active" and h.error_streak == 0


async def test_learned_formats(setup, session):  # noqa: F811
    c, fake = setup
    key = (await c.post("/api/extension/key")).json()["key"]
    H = {"X-Extension-Key": key}
    body = {"invoiceIds": [4223141], "poolSource": "FULLFILMENT", "timeFrom": 1795984519834, "stockId": 77}
    r = await c.post("/api/ext/learned", headers=H, json={"shop_id": 136293, "kind": "get",
                                                         "path": "/seller/shop/136293/v2/invoice/time-slot/get",
                                                         "body": body})
    assert r.status_code == 200
    st = (await c.get("/api/extension")).json()
    assert st["learned"]["136293|get"]["body"] == body
    bad = await c.post("/api/ext/learned", headers=H, json={"shop_id": 1, "kind": "x", "path": "/other", "body": {}})
    assert bad.status_code == 400
    tasks = (await c.get("/api/ext/hunts", headers=H)).json()
    assert tasks["fast_poll_seconds"] == 3
