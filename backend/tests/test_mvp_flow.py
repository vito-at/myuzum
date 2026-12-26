"""Сквозной сценарий MVP: ключ → синк → партии → дашборд → остатки → проблемные заказы."""
import io
from datetime import timedelta

import httpx
import pytest
import respx
from openpyxl import load_workbook
from sqlalchemy import select

from app.cli import create_owner
from app.main import app
from app.models import ApiKey, Sale, SaleReturn, Shop, Sku, SyncRun
from app.sync.service import sync_key
from tests.fake_uzum import FakeUzum


@pytest.fixture
async def fake():
    f = FakeUzum()
    with respx.mock(assert_all_called=False) as router:
        router.route(host="test").pass_through()
        f.install(router)
        yield f


async def login(client, login_, password):
    r = await client.post("/api/auth/login", json={"login": login_, "password": password})
    assert r.status_code == 200, r.text


@pytest.fixture
async def owner_client(session, fake):
    await create_owner("Pixelon", "owner", "owner-pass-1", "Владелец")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        await login(c, "owner", "owner-pass-1")
        yield c


async def full_sync(session):
    key = await session.scalar(select(ApiKey))
    await sync_key(session, key, full=True)


async def sku_id(session, uzum_sku_id):
    return await session.scalar(select(Sku.id).where(Sku.uzum_sku_id == uzum_sku_id))


async def test_bad_key_rejected(owner_client):
    r = await owner_client.post("/api/api-keys", json={"title": "x", "token": "WRONG-KEY-123"})
    assert r.status_code == 400
    assert "отклонил" in r.json()["detail"]


async def test_full_mvp_flow(owner_client, session, fake):
    c = owner_client
    # --- подключение ключа: проверка через /v1/shops, ключ хранится зашифрованным
    r = await c.post("/api/api-keys", json={"title": "Основной", "token": "Bearer GOOD-KEY"})
    assert r.status_code == 200, r.text
    key = await session.scalar(select(ApiKey))
    assert "GOOD-KEY" not in key.token_encrypted and key.token_hint == "-KEY"
    shops = (await c.get("/api/shops")).json()
    assert {s["name"] for s in shops} == {"Pixelon", "All Store"}

    # --- синхронизация
    await full_sync(session)
    runs = (await session.scalars(select(SyncRun))).all()
    assert runs and all(r.status == "ok" for r in runs), [(r.entity, r.error) for r in runs]
    key = await session.scalar(select(ApiKey).execution_options(populate_existing=True))
    assert key.finance_date_unit == "ms" and key.status == "ok"

    sales = {s.uzum_item_id: s for s in (await session.scalars(select(Sale))).all()}
    assert len(sales) == 4
    assert sales[1].sku_id == await sku_id(session, 9001)  # по skuTitle
    assert sales[2].sku_id == await sku_id(session, 9002)  # по sellerSkuCode
    assert sales[4].sku_id == await sku_id(session, 9101)  # единственный SKU товара
    sku9002 = await session.get(Sku, await sku_id(session, 9002))
    assert sku9002.qty_fbs == 4  # из /v3/fbs/sku/stocks

    # возврат по заказу 7002: точная дата из FBS-заказа
    ret = await session.scalar(select(SaleReturn))
    assert ret.date_source == "exact"

    # --- партии (FIFO)
    s9001, s9002 = await sku_id(session, 9001), await sku_id(session, 9002)
    today = fake.now.date()
    r = await c.post("/api/batches", json={"title": "Старый остаток", "arrived_at": str(today - timedelta(days=60)),
                                           "items": [{"sku_id": s9001, "qty": 1, "unit_cost_uzs": 40000},
                                                     {"sku_id": s9002, "qty": 5, "unit_cost_uzs": 30000}]})
    assert r.status_code == 200, r.text
    r = await c.post("/api/batches", json={"title": "Партия №2 из Китая", "arrived_at": str(today - timedelta(days=10)),
                                           "extra_cost_uzs": 10000,
                                           "items": [{"sku_id": s9001, "qty": 10, "unit_cost_uzs": 50000}]})
    assert r.status_code == 200, r.text
    assert r.json()["items"][0]["landed_unit_cost"] == 51000

    await session.refresh(sales[1])
    assert sales[1].cogs_uzs == 40000 + 51000

    # --- ручной расход: реклама Instagram
    r = await c.post("/api/expenses", json={"spent_on": str(today - timedelta(days=1)),
                                            "category": "ads_instagram", "amount_uzs": 12000})
    assert r.status_code == 200, r.text

    # --- дашборд
    r = await c.get("/api/dashboard", params={"date_from": str(today - timedelta(days=6)), "date_to": str(today)})
    assert r.status_code == 200, r.text
    d = r.json()
    s = d["summary"]
    assert s["revenue"] == 2 * 100000 + 2 * 50000  # amount у Uzum уже без возвратов
    assert s["returns_amount"] == 80000
    assert s["commission"] == 40000 and s["logistics"] == 18000
    assert s["cogs"] == 91000
    assert s["net_revenue"] == 300000  # возвраты справочно, повторно не вычитаются
    assert s["gross_profit"] == 300000 - 40000 - 18000 - 91000
    assert s["expenses_uzum"] == 25000  # REFUNDED не учитывается
    assert s["expenses_manual"] == 12000
    assert s["net_profit"] == 151000 - 25000 - 12000
    assert s["orders"] == 3 and s["cancelled_orders"] == 1
    assert s["not_issued_units"] == 2 and s["not_issued_amount"] == 100000
    assert s["missing_cost_units"] == 2
    assert len(d["series"]) == 7
    assert sum(p["net_revenue"] for p in d["series"]) == s["net_revenue"]
    # кабель без себестоимости выглядит прибыльнее — он помечен missing_cost_units
    top = d["products"][0]
    assert top["sku_id"] == await sku_id(session, 9101) and top["missing_cost_units"] == 2
    p9001 = next(x for x in d["products"] if x["sku_id"] == s9001)
    assert p9001["profit"] == 200000 - 30000 - 8000 - 91000
    assert {x["key"] for x in d["expenses"]} == {"uzum:storage", "uzum:ads", "manual:ads_instagram"}
    assert "previous" in d

    # фильтр по магазину
    pix = next(x["id"] for x in shops if x["name"] == "Pixelon")
    d1 = (await c.get("/api/dashboard", params={"shop_id": pix, "date_from": str(today - timedelta(days=6)),
                                                "date_to": str(today)})).json()
    assert d1["summary"]["revenue"] == 200000
    assert d1["summary"]["expenses_manual"] == 0  # общий расход не относится к магазину

    # --- остатки и прогноз
    stock = (await c.get("/api/stock")).json()
    row = next(x for x in stock if x["sku_id"] == s9001)
    assert row["stock"] == 10 and row["unit_cost"] == 51000 and row["state"] in ("ok", "soon")

    # --- проблемные заказы
    p = (await c.get("/api/orders/problems")).json()
    assert [x["order_id"] for x in p["stuck"]] == [7001]
    assert {x["order_id"] for x in p["cancelled"]} == {7200, 7201}
    c7200 = next(x for x in p["cancelled"] if x["order_id"] == 7200)
    assert c7200["reason"] == "Покупатель передумал" and c7200["sku_title"] == "ALL-USBC-1M"
    assert p["returns"][0]["order_id"] == 7002 and p["returns"][0]["sale_at"]
    assert [x["order_id"] for x in p["not_issued"]] == [7201]

    # --- повторный синк: появился возврат по заказу 7100 → событие с датой обнаружения
    fake.finance[0]["amountReturns"] = 1
    await full_sync(session)
    rets = (await session.scalars(select(SaleReturn).order_by(SaleReturn.id))).all()
    assert len(rets) == 2 and rets[1].date_source == "detected" and rets[1].qty == 1
    assert await session.scalar(select(Sale.id).where(Sale.uzum_item_id == 1))  # без дублей
    assert len((await session.scalars(select(Sale))).all()) == 4

    # --- менеджер не видит себестоимость и прибыль
    r = await c.post("/api/users", json={"login": "manager", "password": "manager-pass", "role": "manager"})
    assert r.status_code == 200, r.text
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as m:
        await login(m, "manager", "manager-pass")
        md = (await m.get("/api/dashboard")).json()
        assert "net_profit" not in md["summary"] and "cogs" not in md["summary"]
        assert "revenue" in md["summary"]
        assert all("profit" not in x for x in md["products"])
        assert (await m.get("/api/batches")).status_code == 403
        assert "unit_cost" not in (await m.get("/api/stock")).json()[0]
        mx = await m.get("/api/export.xlsx")
        assert mx.status_code == 200
        mwb = load_workbook(io.BytesIO(mx.content))
        mtext = " ".join(str(c.value) for ws in mwb for row in ws.iter_rows() for c in row if c.value)
        assert "Чистая прибыль" not in mtext and "Себестоимость" not in mtext and "Выручка" in mtext

    # --- экспорт в Excel (владелец)
    x = await c.get("/api/export.xlsx", params={"date_from": str(today - timedelta(days=6)), "date_to": str(today)})
    assert x.status_code == 200 and "spreadsheetml" in x.headers["content-type"]
    wb = load_workbook(io.BytesIO(x.content))
    assert wb.sheetnames == ["Сводка", "По дням", "Товары", "Расходы", "Остатки", "Зависшие FBS", "Отмены",
                             "Возвраты", "Не выдано"]
    summary = {r[0]: r[1] for r in wb["Сводка"].iter_rows(values_only=True) if r and r[0]}
    assert summary["Выручка (Uzum уже вычел возвраты и отмены)"] == 300000
    assert summary["Чистая прибыль"] == 151000 - 25000 - 12000
    assert wb["По дням"].max_row == 8


async def test_invalid_key_marks_error(owner_client, session, fake):
    r = await owner_client.post("/api/api-keys", json={"token": "GOOD-KEY"})
    assert r.status_code == 200
    key = await session.scalar(select(ApiKey))
    from app.security import encrypt_secret
    key.token_encrypted = encrypt_secret("REVOKED-KEY")
    await session.commit()
    await sync_key(session, key)
    key = await session.scalar(select(ApiKey).execution_options(populate_existing=True))
    assert key.status == "error" and "403" in key.last_error
    assert await session.scalar(select(Shop.id))  # магазины не удалены
