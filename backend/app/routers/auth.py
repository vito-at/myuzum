from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy import select

from app.config import get_settings
from app.deps import OwnerDep, SessionDep, UserDep
from app.models import User
from app.security import COOKIE_NAME, create_session_token, hash_password, verify_password

router = APIRouter(prefix="/api", tags=["auth"])


class LoginIn(BaseModel):
    login: str
    password: str


def user_out(u: User) -> dict:
    return {"id": u.id, "login": u.login, "full_name": u.full_name, "role": u.role,
            "is_active": u.is_active, "telegram_linked": u.telegram_chat_id is not None}


@router.post("/auth/login")
async def login(body: LoginIn, response: Response, session: SessionDep):
    user = await session.scalar(select(User).where(User.login == body.login.strip().lower()))
    if not user or not user.is_active or not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Неверный логин или пароль")
    s = get_settings()
    response.set_cookie(COOKIE_NAME, create_session_token(user.id), httponly=True, samesite="lax",
                        secure=s.cookie_secure, max_age=s.session_days * 86400, path="/")
    return user_out(user)


@router.post("/auth/logout")
async def logout(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}


@router.get("/auth/me")
async def me(user: UserDep):
    return user_out(user)


class PasswordIn(BaseModel):
    old_password: str
    new_password: str


@router.post("/auth/password")
async def change_password(body: PasswordIn, user: UserDep, session: SessionDep):
    if not verify_password(body.old_password, user.password_hash):
        raise HTTPException(400, "Старый пароль неверный")
    if len(body.new_password) < 8:
        raise HTTPException(400, "Пароль должен быть не короче 8 символов")
    user.password_hash = hash_password(body.new_password)
    await session.commit()
    return {"ok": True}


# ---- пользователи (владелец управляет сотрудниками)

class UserIn(BaseModel):
    login: str
    password: str
    full_name: str = ""
    role: str = "manager"


class UserPatch(BaseModel):
    full_name: str | None = None
    role: str | None = None
    is_active: bool | None = None
    password: str | None = None


@router.get("/users")
async def list_users(owner: OwnerDep, session: SessionDep):
    users = (await session.scalars(select(User).where(User.org_id == owner.org_id).order_by(User.id))).all()
    return [user_out(u) for u in users]


@router.post("/users")
async def create_user(body: UserIn, owner: OwnerDep, session: SessionDep):
    if body.role not in ("owner", "manager"):
        raise HTTPException(400, "Роль: owner или manager")
    if len(body.password) < 8:
        raise HTTPException(400, "Пароль должен быть не короче 8 символов")
    login = body.login.strip().lower()
    if await session.scalar(select(User).where(User.login == login)):
        raise HTTPException(400, "Такой логин уже есть")
    u = User(org_id=owner.org_id, login=login, password_hash=hash_password(body.password),
             full_name=body.full_name, role=body.role)
    session.add(u)
    await session.commit()
    return user_out(u)


@router.patch("/users/{user_id}")
async def patch_user(user_id: int, body: UserPatch, owner: OwnerDep, session: SessionDep):
    u = await session.get(User, user_id)
    if not u or u.org_id != owner.org_id:
        raise HTTPException(404, "Пользователь не найден")
    if u.id == owner.id and (body.role == "manager" or body.is_active is False):
        raise HTTPException(400, "Нельзя понизить или отключить самого себя")
    if body.full_name is not None:
        u.full_name = body.full_name
    if body.role in ("owner", "manager"):
        u.role = body.role
    if body.is_active is not None:
        u.is_active = body.is_active
    if body.password:
        if len(body.password) < 8:
            raise HTTPException(400, "Пароль должен быть не короче 8 символов")
        u.password_hash = hash_password(body.password)
    await session.commit()
    return user_out(u)
