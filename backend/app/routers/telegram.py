from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.deps import OwnerDep, SessionDep
from app.models import TelegramBot
from app.security import decrypt_secret, encrypt_secret
from app.services.telegram import LINK_TTL, TelegramError, bot_for_org, new_link_code, tg_call
from app.services.tg_reports import daily_report

router = APIRouter(prefix="/api/telegram", tags=["telegram"])


@router.get("")
async def status(owner: OwnerDep, session: SessionDep):
    bot = await bot_for_org(session, owner.org_id)
    return {"bot_configured": bot is not None, "bot_username": bot.username if bot else None,
            "bot_error": bot.last_error if bot else None, "linked": owner.telegram_chat_id is not None}


class BotIn(BaseModel):
    token: str


@router.put("/bot")
async def set_bot(body: BotIn, owner: OwnerDep, session: SessionDep):
    token = body.token.strip()
    if ":" not in token or len(token) < 30:
        raise HTTPException(400, "Это не похоже на токен бота. Он выглядит как 123456789:AA… — "
                                 "возьмите его в @BotFather")
    try:
        me = await tg_call(token, "getMe")
        await tg_call(token, "deleteWebhook")  # бот читает сообщения через getUpdates
    except TelegramError as e:
        raise HTTPException(400, str(e)) from e
    bot = await bot_for_org(session, owner.org_id)
    if bot is None:
        bot = TelegramBot(org_id=owner.org_id, token_encrypted="", username="")
        session.add(bot)
    bot.token_encrypted, bot.username = encrypt_secret(token), me["username"]
    bot.updates_offset, bot.last_error = 0, None
    await session.commit()
    return {"bot_username": bot.username}


@router.delete("/bot")
async def delete_bot(owner: OwnerDep, session: SessionDep):
    bot = await bot_for_org(session, owner.org_id)
    if bot:
        await session.delete(bot)
        await session.commit()
    return {"ok": True}


@router.post("/link")
async def link(owner: OwnerDep, session: SessionDep):
    bot = await bot_for_org(session, owner.org_id)
    if bot is None:
        raise HTTPException(400, "Сначала подключите бота: вставьте его токен из @BotFather")
    owner.telegram_link_code = new_link_code()
    owner.telegram_link_expires = datetime.now(UTC) + LINK_TTL
    await session.commit()
    return {"url": f"https://t.me/{bot.username}?start={owner.telegram_link_code}"}


@router.delete("/link")
async def unlink(owner: OwnerDep, session: SessionDep):
    owner.telegram_chat_id = None
    await session.commit()
    return {"ok": True}


@router.post("/report")
async def report_now(owner: OwnerDep, session: SessionDep):
    """Прислать итоги дня прямо сейчас (посмотреть, как выглядит отчёт)."""
    if owner.telegram_chat_id is None:
        raise HTTPException(400, "Telegram ещё не подключён")
    bot = await bot_for_org(session, owner.org_id)
    try:
        await tg_call(decrypt_secret(bot.token_encrypted), "sendMessage", chat_id=owner.telegram_chat_id,
                      text=await daily_report(session, owner.org_id), parse_mode="HTML")
    except TelegramError as e:
        raise HTTPException(502, str(e)) from e
    return {"ok": True}


@router.post("/test")
async def test(owner: OwnerDep, session: SessionDep):
    bot = await bot_for_org(session, owner.org_id)
    if bot is None or owner.telegram_chat_id is None:
        raise HTTPException(400, "Telegram ещё не подключён")
    try:
        await tg_call(decrypt_secret(bot.token_encrypted), "sendMessage", chat_id=owner.telegram_chat_id,
                      text="Проверка: уведомления MyUzum работают ✅")
    except TelegramError as e:
        raise HTTPException(502, str(e)) from e
    return {"ok": True}
