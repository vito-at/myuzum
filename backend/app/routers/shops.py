from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.deps import OwnerDep, SessionDep, UserDep
from app.models import ApiKey, Shop, SyncRun
from app.security import encrypt_secret
from app.sync.service import sync_shops
from app.uzum.client import UzumAuthError, UzumClient, UzumError

router = APIRouter(prefix="/api", tags=["shops"])


def key_out(k: ApiKey) -> dict:
    return {"id": k.id, "title": k.title, "token_hint": k.token_hint, "status": k.status,
            "last_ok_at": k.last_ok_at, "last_error": k.last_error,
            "sync_requested_at": k.sync_requested_at, "finance_date_unit": k.finance_date_unit}


@router.get("/shops")
async def list_shops(user: UserDep, session: SessionDep):
    shops = (await session.scalars(select(Shop).where(Shop.org_id == user.org_id).order_by(Shop.id))).all()
    return [{"id": s.id, "name": s.name, "uzum_shop_id": s.uzum_shop_id, "is_active": s.is_active,
             "api_key_id": s.api_key_id} for s in shops]


class ShopPatch(BaseModel):
    is_active: bool


@router.patch("/shops/{shop_id}")
async def patch_shop(shop_id: int, body: ShopPatch, owner: OwnerDep, session: SessionDep):
    shop = await session.get(Shop, shop_id)
    if not shop or shop.org_id != owner.org_id:
        raise HTTPException(404, "Магазин не найден")
    shop.is_active = body.is_active
    await session.commit()
    return {"ok": True}


@router.get("/api-keys")
async def list_keys(owner: OwnerDep, session: SessionDep):
    keys = (await session.scalars(select(ApiKey).where(ApiKey.org_id == owner.org_id).order_by(ApiKey.id))).all()
    return [key_out(k) for k in keys]


class KeyIn(BaseModel):
    title: str = "Uzum"
    token: str = Field(min_length=8)


@router.post("/api-keys")
async def add_key(body: KeyIn, owner: OwnerDep, session: SessionDep):
    token = body.token.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    # Проверяем ключ: GET /v1/shops
    try:
        async with UzumClient(token) as client:
            shops = await client.list_shops()
    except UzumAuthError as e:
        raise HTTPException(400, f"Uzum отклонил ключ: {e}") from e
    except UzumError as e:
        raise HTTPException(502, f"Uzum API недоступен: {e}") from e
    if not shops:
        raise HTTPException(400, "Ключ рабочий, но магазинов по нему не найдено")

    key = ApiKey(org_id=owner.org_id, title=body.title, token_encrypted=encrypt_secret(token),
                 token_hint=token[-4:], status="ok", last_ok_at=datetime.now(UTC),
                 sync_requested_at=datetime.now(UTC))
    session.add(key)
    await session.flush()

    class _Static:
        async def list_shops(self):
            return shops

    await sync_shops(session, key, _Static())  # type: ignore[arg-type]
    await session.commit()
    return {**key_out(key), "shops": shops}


@router.delete("/api-keys/{key_id}")
async def delete_key(key_id: int, owner: OwnerDep, session: SessionDep):
    key = await session.get(ApiKey, key_id)
    if not key or key.org_id != owner.org_id:
        raise HTTPException(404, "Ключ не найден")
    await session.delete(key)
    await session.commit()
    return {"ok": True}


@router.post("/sync")
async def request_sync(user: UserDep, session: SessionDep, full: bool = False):
    """Поставить синхронизацию в очередь — её подхватит worker в течение ~30 секунд."""
    keys = (await session.scalars(select(ApiKey).where(ApiKey.org_id == user.org_id))).all()
    for k in keys:
        k.sync_requested_at = datetime.now(UTC)
    await session.commit()
    return {"queued": len(keys)}


@router.get("/sync/runs")
async def sync_runs(user: UserDep, session: SessionDep, limit: int = 50):
    rows = (await session.execute(
        select(SyncRun, Shop.name).join(ApiKey, ApiKey.id == SyncRun.api_key_id)
        .outerjoin(Shop, Shop.id == SyncRun.shop_id)
        .where(ApiKey.org_id == user.org_id).order_by(SyncRun.id.desc()).limit(min(limit, 200))
    )).all()
    return [{"id": r.id, "entity": r.entity, "shop": name, "status": r.status, "rows": r.rows,
             "error": r.error, "started_at": r.started_at, "finished_at": r.finished_at} for r, name in rows]
