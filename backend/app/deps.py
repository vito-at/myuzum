from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.models import User
from app.security import COOKIE_NAME, decode_session_token

SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def current_user(session: SessionDep,
                       token: Annotated[str | None, Cookie(alias=COOKIE_NAME)] = None) -> User:
    user_id = decode_session_token(token) if token else None
    user = await session.get(User, user_id) if user_id else None
    if not user or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Требуется вход")
    return user


async def owner_user(user: Annotated[User, Depends(current_user)]) -> User:
    if user.role != "owner":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Доступно только владельцу")
    return user


UserDep = Annotated[User, Depends(current_user)]
OwnerDep = Annotated[User, Depends(owner_user)]
