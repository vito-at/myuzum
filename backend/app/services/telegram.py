"""Telegram-уведомления владельцу: свой бот продавца (токен из @BotFather).

- Привязка: в «Настройках» владелец получает ссылку t.me/<бот>?start=<код>, нажимает Start — бот
  запоминает его chat_id.
- Уведомления: события робота слотов (слот пойман, задание остановлено) отправляются владельцам организации.
Бот работает через getUpdates (без вебхука), опрос — фоновым процессом worker.
"""
from __future__ import annotations

import html
import logging
import secrets
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import FboInvoice, SlotHunt, SlotHuntEvent, TelegramBot, User
from app.security import decrypt_secret
from app.services.tg_reports import daily_report, report_for, today_local

log = logging.getLogger("telegram")

API = "https://api.telegram.org"
NOTIFY_KINDS = {"booked": "✅ <b>Слот пойман!</b>", "failed": "⚠️ <b>Робот слотов остановил задание</b>",
                "paused": "⏸ <b>Робот слотов поставил задание на паузу</b>"}
LINK_TTL = timedelta(minutes=30)
REPORT_COMMANDS = {"/today": "today", "/week": "week", "/month": "month", "/stock": "stock"}
HELP = ("<b>Команды</b>\n/today — продажи и прибыль за сегодня\n/week — за 7 дней\n/month — с начала месяца\n"
        "/stock — что пора заказывать из Китая\n/stop — отключить уведомления\n\n"
        "Каждый день в 21:00 пришлю итоги дня.")


class TelegramError(Exception):
    pass


async def tg_call(token: str, method: str, transport: httpx.AsyncBaseTransport | None = None, **params) -> dict:
    try:
        async with httpx.AsyncClient(timeout=20, transport=transport) as c:
            r = await c.post(f"{API}/bot{token}/{method}", json=params)
    except httpx.TransportError as e:
        raise TelegramError(f"Нет связи с Telegram: {e!r}") from e
    data = r.json() if r.content else {}
    if r.status_code == 401:
        raise TelegramError("Telegram не принял токен бота — проверьте его в @BotFather")
    if not data.get("ok"):
        raise TelegramError(f"Telegram: {data.get('description') or r.status_code}")
    return data["result"]


def new_link_code() -> str:
    return secrets.token_urlsafe(9).replace("-", "x").replace("_", "y")


async def bot_for_org(session: AsyncSession, org_id: int) -> TelegramBot | None:
    return await session.scalar(select(TelegramBot).where(TelegramBot.org_id == org_id))


async def send_to_owners(session: AsyncSession, org_id: int, text: str,
                         transport: httpx.AsyncBaseTransport | None = None) -> int:
    bot = await bot_for_org(session, org_id)
    if bot is None:
        return 0
    owners = (await session.scalars(select(User).where(
        User.org_id == org_id, User.role == "owner", User.is_active.is_(True),
        User.telegram_chat_id.is_not(None)))).all()
    token = decrypt_secret(bot.token_encrypted)
    sent = 0
    for u in owners:
        try:
            await tg_call(token, "sendMessage", transport, chat_id=u.telegram_chat_id, text=text, parse_mode="HTML",
                          disable_web_page_preview=True)
            sent += 1
        except TelegramError as e:
            log.warning("telegram send to user %s failed: %s", u.id, e)
            bot.last_error = str(e)[:500]
    return sent


async def handle_updates(session: AsyncSession, transport: httpx.AsyncBaseTransport | None = None) -> None:
    """Обработать новые сообщения боту: /start <код> — привязка, /stop — отвязка."""
    for bot in (await session.scalars(select(TelegramBot))).all():
        token = decrypt_secret(bot.token_encrypted)
        try:
            updates = await tg_call(token, "getUpdates", transport, offset=bot.updates_offset, timeout=0,
                                    allowed_updates=["message"])
        except TelegramError as e:
            bot.last_error = str(e)[:500]
            continue
        bot.last_error = None
        for upd in updates:
            bot.updates_offset = max(bot.updates_offset, upd["update_id"] + 1)
            msg = upd.get("message") or {}
            chat_id = (msg.get("chat") or {}).get("id")
            text = (msg.get("text") or "").strip()
            if not chat_id or not text:
                continue
            reply = await _command(session, bot, chat_id, text)
            if reply:
                try:
                    await tg_call(token, "sendMessage", transport, chat_id=chat_id, text=reply, parse_mode="HTML")
                except TelegramError as e:
                    log.warning("telegram reply failed: %s", e)
    await session.commit()


async def _command(session: AsyncSession, bot: TelegramBot, chat_id: int, text: str) -> str | None:
    parts = text.split()
    cmd = parts[0].split("@")[0].lower()
    if cmd == "/start" and len(parts) > 1:
        user = await session.scalar(select(User).where(User.org_id == bot.org_id,
                                                       User.telegram_link_code == parts[1]))
        if user is None or not user.telegram_link_expires or user.telegram_link_expires < datetime.now(UTC):
            return "Ссылка устарела. Откройте «Настройки» → Telegram на сайте и нажмите «Подключить» ещё раз."
        user.telegram_chat_id, user.telegram_link_code, user.telegram_link_expires = chat_id, None, None
        return ("Готово! Telegram подключён ✅\n\nБуду писать, когда робот поймает слот поставки "
                "или остановит задание, и каждый день в 21:00 присылать итоги дня.\n\n" + HELP)
    if cmd == "/start":
        return "Привет! Чтобы получать уведомления, откройте на сайте «Настройки» → Telegram и нажмите «Подключить»."
    if cmd in REPORT_COMMANDS or cmd == "/help":
        owner = await session.scalar(select(User).where(User.org_id == bot.org_id, User.telegram_chat_id == chat_id,
                                                        User.role == "owner", User.is_active.is_(True)))
        if owner is None:
            return "Этот чат не подключён. Откройте на сайте «Настройки» → Telegram и нажмите «Подключить»."
        if cmd == "/help":
            return HELP
        return await report_for(session, bot.org_id, REPORT_COMMANDS[cmd])
    if cmd == "/stop":
        for u in (await session.scalars(select(User).where(User.org_id == bot.org_id,
                                                           User.telegram_chat_id == chat_id))).all():
            u.telegram_chat_id = None
        return "Уведомления отключены. Подключить снова можно в «Настройках» на сайте."
    return None


async def send_pending_events(session: AsyncSession, transport: httpx.AsyncBaseTransport | None = None) -> int:
    """Отправить в Telegram новые важные события робота слотов (каждое — один раз)."""
    since = datetime.now(UTC) - timedelta(days=1)
    rows = (await session.execute(
        select(SlotHuntEvent, SlotHunt).join(SlotHunt, SlotHunt.id == SlotHuntEvent.hunt_id)
        .where(SlotHuntEvent.kind.in_(list(NOTIFY_KINDS)), SlotHuntEvent.notified_at.is_(None),
               SlotHuntEvent.created_at >= since)
        .order_by(SlotHuntEvent.id).limit(50)
    )).all()
    sent = 0
    for ev, hunt in rows:
        inv = await session.get(FboInvoice, hunt.invoice_id)
        title = NOTIFY_KINDS[ev.kind]
        extra = f"\nСклад: {html.escape(inv.stock_title)}" if inv and inv.stock_title else ""
        text = f"{title}\n{html.escape(ev.message)}{extra}"
        sent += await send_to_owners(session, hunt.org_id, text, transport)
        ev.notified_at = datetime.now(UTC)
    await session.commit()
    return sent


async def send_daily_reports(session: AsyncSession, transport: httpx.AsyncBaseTransport | None = None,
                             force: bool = False) -> int:
    """Итоги дня владельцам (один раз в день; force — отправить сейчас, не отмечая день)."""
    sent = 0
    today = today_local()
    for bot in (await session.scalars(select(TelegramBot))).all():
        if not force and bot.last_daily_report == today:
            continue
        text = await daily_report(session, bot.org_id)
        sent += await send_to_owners(session, bot.org_id, text, transport)
        if not force:
            bot.last_daily_report = today
    await session.commit()
    return sent
