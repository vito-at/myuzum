"""Фоновый процесс: синхронизация по расписанию и по запросу из интерфейса."""
import asyncio
import logging
from collections import defaultdict

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy import select

from app.config import get_settings
from app.db import SessionLocal
from app.models import ApiKey
from app.services.slot_hunter import run_active_hunts, set_provider_factory
from app.sync.service import STEPS_ALL, sync_key
from app.uzum.cabinet import CabinetProvider

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("worker")

_locks: dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)


async def run_for_all_keys(steps: tuple[str, ...], full: bool = False, only_requested: bool = False) -> None:
    async with SessionLocal() as session:
        q = select(ApiKey.id)
        if only_requested:
            q = q.where(ApiKey.sync_requested_at.is_not(None))
        key_ids = list((await session.scalars(q)).all())
    for key_id in key_ids:
        lock = _locks[key_id]
        if lock.locked() and not only_requested:
            log.info("key %s busy, skip %s", key_id, steps)
            continue
        async with lock, SessionLocal() as session:
            key = await session.get(ApiKey, key_id)
            if key is None:
                continue
            if only_requested:
                key.sync_requested_at = None
                await session.commit()
            log.info("sync key=%s steps=%s full=%s", key_id, steps, full)
            await sync_key(session, key, steps, full=full)


async def hunt_slots() -> None:
    """Проверка свободных слотов FBO по активным заданиям."""
    async with SessionLocal() as session:
        await run_active_hunts(session)


async def main() -> None:
    set_provider_factory(lambda org_id: CabinetProvider(org_id))
    tz = get_settings().tz
    sched = AsyncIOScheduler(timezone=tz, job_defaults={"coalesce": True, "max_instances": 1,
                                                        "misfire_grace_time": 300})
    # Запрос «синхронизировать сейчас» из интерфейса (и первичная загрузка нового ключа)
    sched.add_job(run_for_all_keys, "interval", seconds=30, args=[STEPS_ALL, True, True], id="requested")
    sched.add_job(run_for_all_keys, "interval", minutes=10, args=[("stocks", "fbs_orders")], id="orders")
    sched.add_job(run_for_all_keys, "interval", minutes=30, args=[("products", "finance")], id="finance")
    sched.add_job(run_for_all_keys, "interval", minutes=60, args=[("shops", "expenses")], id="expenses")
    sched.add_job(run_for_all_keys, "cron", hour=3, minute=15, args=[STEPS_ALL, True], id="nightly_full")
    sched.add_job(run_for_all_keys, "interval", minutes=15, args=[("fbo_invoices",)], id="fbo_invoices")
    sched.add_job(hunt_slots, "interval", seconds=get_settings().slot_hunt_interval_seconds, id="slot_hunt",
                  jitter=5)
    sched.start()
    log.info("worker started")
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
