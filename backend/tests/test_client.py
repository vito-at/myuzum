import httpx
import pytest
import respx

from app.uzum.client import UzumAuthError, UzumClient, UzumDailyLimitError

BASE = "https://api-seller.uzum.uz/api/seller-openapi"


async def _nosleep(_):
    return None


@respx.mock
async def test_auth_header_without_bearer_and_retry_on_429():
    route = respx.get(f"{BASE}/v1/shops").mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": "1"}),
        httpx.Response(503),
        httpx.Response(200, json=[{"id": 1, "name": "Pixelon"}]),
    ])
    async with UzumClient("SECRET", sleep=_nosleep) as c:
        assert await c.list_shops() == [{"id": 1, "name": "Pixelon"}]
    assert route.call_count == 3
    req = route.calls.last.request
    assert req.headers["Authorization"] == "SECRET"
    assert "X-Request-Id" in req.headers


@respx.mock
async def test_403_raises_auth_error_without_retry():
    route = respx.get(f"{BASE}/v1/shops").mock(return_value=httpx.Response(403, text="RBAC"))
    async with UzumClient("BAD", sleep=_nosleep) as c:
        with pytest.raises(UzumAuthError):
            await c.list_shops()
    assert route.call_count == 1


@respx.mock
async def test_daily_limit():
    respx.get(f"{BASE}/v1/shops").mock(return_value=httpx.Response(
        200, json=[], headers={"X-RateLimit-Remaining-Per-Day": "0"}))
    async with UzumClient("K", sleep=_nosleep) as c:
        with pytest.raises(UzumDailyLimitError):
            await c.list_shops()


@respx.mock
async def test_stocks_cursor_pagination():
    def handler(request):
        cursor = int(request.url.params["skuIdFrom"])
        size = int(request.url.params["size"])
        ids = [i for i in range(1, 251) if i > cursor][:size]
        return httpx.Response(200, json={"payload": {"skuAmountList": [{"skuId": i, "amount": 1} for i in ids]},
                                         "errors": [], "timestamp": "2026-01-01T00:00:00Z"})
    respx.get(f"{BASE}/v3/fbs/sku/stocks").mock(side_effect=handler)
    async with UzumClient("K", sleep=_nosleep) as c:
        got = [x["skuId"] async for x in c.iter_fbs_stocks()]
    assert got == list(range(1, 251))


@respx.mock
async def test_fbs_orders_requires_shop_ids_csv():
    route = respx.get(f"{BASE}/v2/fbs/orders").mock(
        return_value=httpx.Response(200, json={"payload": {"orders": [], "totalAmount": 0}, "errors": []}))
    async with UzumClient("K", sleep=_nosleep) as c:
        _ = [x async for x in c.iter_fbs_orders([11, 22], 1, 2)]
    assert route.calls.last.request.url.params["shopIds"] == "11,22"
