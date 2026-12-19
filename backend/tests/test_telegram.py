"""Telegram-уведомления: подключение бота, привязка по ссылке, уведомление «слот пойман» (один раз), /stop."""
import json
from datetime import UTC, datetime, timedelta

import httpx
import respx
from sqlalchemy import select

from app.models import SlotHunt, SlotHuntEvent, TelegramBot, User
from app.services.telegram import handle_updates, send_pending_events
from tests.test_slot_hunter import setup  # noqa: F401 — фикстура

TOKEN = "123456789:AAEexampleexampleexampleexampleXYZ"


class FakeTelegram:
    def __init__(self):
        self.updates: list[dict] = []
        self.sent: list[dict] = []
        self.next_id = 1

    def push(self, chat_id: int, text: str):
        self.updates.append({"update_id": self.next_id, "message": {"chat": {"id": chat_id}, "text": text}})
        self.next_id += 1

    def handler(self, request: httpx.Request):
        token, method = request.url.path.split("/bot", 1)[1].split("/")
        if token != TOKEN:
            return httpx.Response(401, json={"ok": False, "description": "Unauthorized"})
        body = json.loads(request.content or b"{}")
        if method == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"username": "pixelon_test_bot"}})
        if method == "deleteWebhook":
            return httpx.Response(200, json={"ok": True, "result": True})
        if method == "getUpdates":
            res = [u for u in self.updates if u["update_id"] >= body.get("offset", 0)]
            return httpx.Response(200, json={"ok": True, "result": res})
        if method == "sendMessage":
            self.sent.append(body)
            return httpx.Response(200, json={"ok": True, "result": {"message_id": len(self.sent)}})
        return httpx.Response(404, json={"ok": False, "description": "no method"})


async def test_telegram_flow(setup, session):  # noqa: F811
    c, fake = setup
    tg = FakeTelegram()
    with respx.mock(assert_all_called=False) as r:
        r.route(host="test").pass_through()
        r.route(host="api.telegram.org").mock(side_effect=tg.handler)

        assert (await c.get("/api/telegram")).json() == {"bot_configured": False, "bot_username": None,
                                                         "bot_error": None, "linked": False}
        assert (await c.put("/api/telegram/bot", json={"token": "nonsense"})).status_code == 400
        bad = await c.put("/api/telegram/bot", json={"token": "123456789:AAEwrongwrongwrongwrongwrongwrong"})
        assert bad.status_code == 400 and "токен" in bad.json()["detail"]
        ok = await c.put("/api/telegram/bot", json={"token": TOKEN})
        assert ok.json() == {"bot_username": "pixelon_test_bot"}
        bot = await session.scalar(select(TelegramBot))
        assert TOKEN not in bot.token_encrypted

        url = (await c.post("/api/telegram/link")).json()["url"]
        assert url.startswith("https://t.me/pixelon_test_bot?start=")
        code = url.split("start=")[1]

        # чужой/неверный код и привязка по правильному
        tg.push(777, "/start wrongcode")
        tg.push(555, f"/start {code}")
        await handle_updates(session)
        owner = await session.scalar(select(User).where(User.login == "owner"))
        await session.refresh(owner)
        assert owner.telegram_chat_id == 555 and owner.telegram_link_code is None
        assert "устарела" in tg.sent[0]["text"] and tg.sent[0]["chat_id"] == 777
        assert "подключён" in tg.sent[1]["text"] and tg.sent[1]["chat_id"] == 555
        await handle_updates(session)  # те же сообщения повторно не обрабатываются
        assert len(tg.sent) == 2
        assert (await c.get("/api/telegram")).json()["linked"] is True

        # событие «слот пойман» → одно сообщение владельцу; служебные события не шлются
        inv = (await c.get("/api/fbo/invoices")).json()[0]
        d = str((datetime.now(UTC) + timedelta(days=2)).date())
        hunt = (await c.post("/api/slot-hunts", json={"invoice_id": inv["id"], "date_from": d, "date_to": d})).json()
        session.add(SlotHuntEvent(hunt_id=hunt["id"], kind="booked",
                                  message="Поставка №110003001 забронирована на 22.12.2026 09:00–21:00"))
        await session.commit()
        assert await send_pending_events(session) == 1
        msg = tg.sent[-1]
        assert msg["chat_id"] == 555 and "Слот пойман" in msg["text"] and "110003001" in msg["text"]
        assert await send_pending_events(session) == 0  # не дублируется

        assert (await c.post("/api/telegram/test")).status_code == 200
        assert "работают" in tg.sent[-1]["text"]

        # /stop отвязывает
        tg.push(555, "/stop")
        await handle_updates(session)
        await session.refresh(owner)
        assert owner.telegram_chat_id is None
        h = await session.get(SlotHunt, hunt["id"])
        assert h is not None


async def test_reports_and_commands(setup, session):  # noqa: F811
    from app.models import ApiKey
    from app.services.telegram import send_daily_reports
    from app.sync.service import sync_key

    c, fake = setup
    key = await session.scalar(select(ApiKey))
    await sync_key(session, key, full=True)  # продажи из фейкового Uzum (вчера и позавчера)

    tg = FakeTelegram()
    with respx.mock(assert_all_called=False) as r:
        r.route(host="test").pass_through()
        r.route(host="api.telegram.org").mock(side_effect=tg.handler)
        await c.put("/api/telegram/bot", json={"token": TOKEN})
        code = (await c.post("/api/telegram/link")).json()["url"].split("start=")[1]
        tg.push(555, f"/start {code}")
        await handle_updates(session)
        assert "/today" in tg.sent[-1]["text"]  # после привязки бот показывает команды

        tg.push(555, "/week")
        tg.push(999, "/today")  # чужой чат
        tg.push(555, "/stock")
        tg.push(555, "/help")
        await handle_updates(session)
        week, stranger, stock, help_ = tg.sent[-4:]
        assert week["chat_id"] == 555 and "7 дней" in week["text"] and "Выручка" in week["text"]
        assert "300 000 сум" in week["text"]  # выручка 380 000 − возвраты 80 000 — как на дашборде
        assert "ТОП товаров" in week["text"] and "All Store" in week["text"]
        assert stranger["chat_id"] == 999 and "не подключён" in stranger["text"]
        assert "заказывать" in stock["text"]
        assert "/month" in help_["text"]

        # итоги дня: один раз в день, «сейчас» — без отметки дня
        before = len(tg.sent)
        assert await send_daily_reports(session) == 1
        assert "Итоги дня" in tg.sent[-1]["text"] and "Пора заказывать" in tg.sent[-1]["text"]
        assert await send_daily_reports(session) == 0
        assert (await c.post("/api/telegram/report")).status_code == 200
        assert len(tg.sent) == before + 2
