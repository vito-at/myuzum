"""Фейковый Uzum Seller API на respx — ответы по схемам из официального Swagger."""
from datetime import UTC, datetime, timedelta

import httpx

BASE = "https://api-seller.uzum.uz/api/seller-openapi"


def ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


def wrap(payload):
    return {"payload": payload, "errors": [], "timestamp": "2026-11-27T00:00:00Z"}


class FakeUzum:
    def __init__(self):
        now = datetime.now(UTC)
        self.now = now
        self.shops = [{"id": 1001, "name": "Pixelon"}, {"id": 1002, "name": "All Store"}]
        self.products = {
            1001: [{"productId": 501, "title": "Чехол iPhone 15", "category": "Чехлы",
                    "status": {"value": "IN_STOCK"}, "skuList": [
                        {"skuId": 9001, "skuTitle": "PIXELON-IP15-BLACK", "productTitle": "Чехол iPhone 15",
                         "barcode": 4780000000011, "price": 100000, "quantityActive": 10, "quantityFbs": 0,
                         "avgdsales": 0.5},
                        {"skuId": 9002, "skuTitle": "PIXELON-IP15-WHITE", "productTitle": "Чехол iPhone 15",
                         "sellerItemCode": "IP15-WHITE", "price": 80000, "quantityActive": 0,
                         "quantityFbs": 1},
                    ]}],
            1002: [{"productId": 601, "title": "Кабель USB-C", "status": {"value": "IN_STOCK"}, "skuList": [
                {"skuId": 9101, "skuTitle": "ALL-USBC-1M", "productTitle": "Кабель USB-C", "price": 50000,
                 "quantityActive": 3, "quantityFbs": 0}]}],
        }
        self.stocks = [{"skuId": 9002, "amount": 4}]
        self.fbs_orders = [
            {"id": 7001, "shopId": 1001, "status": "CREATED", "scheme": "FBS",
             "dateCreated": (now - timedelta(days=2)).isoformat(),
             "acceptUntil": (now - timedelta(days=1)).isoformat(), "price": 100000},
            {"id": 7200, "shopId": 1002, "status": "CANCELED", "scheme": "FBS",
             "dateCreated": (now - timedelta(days=1)).isoformat(),
             "dateCancelled": (now - timedelta(hours=20)).isoformat(),
             "cancelReason": "Покупатель передумал", "price": 50000},
            {"id": 7002, "shopId": 1001, "status": "RETURNED", "scheme": "FBS",
             "dateCreated": (now - timedelta(days=3)).isoformat(),
             "returnDate": (now - timedelta(days=1)).isoformat(), "price": 80000},
        ]
        self.finance = [
            {"id": 1, "orderId": 7100, "shopId": 1001, "productId": 501, "skuTitle": "PIXELON-IP15-BLACK",
             "productTitle": "Чехол iPhone 15", "status": "TO_WITHDRAW", "date": ms(now - timedelta(days=2)),
             "dateIssued": ms(now - timedelta(days=1)), "sellPrice": 100000, "amount": 2, "amountReturns": 0,
             "cancelled": 0, "commission": 30000, "logisticDeliveryFee": 8000, "sellerProfit": 162000},
            {"id": 2, "orderId": 7002, "shopId": 1001, "productId": 501, "skuTitle": "что-то другое",
             "sellerSkuCode": "IP15-WHITE", "productTitle": "Чехол iPhone 15", "status": "PROCESSING",
             "date": ms(now - timedelta(days=3)), "dateIssued": None, "sellPrice": 80000, "amount": 0,
             "amountReturns": 1, "cancelled": None, "commission": 0, "logisticDeliveryFee": 4000},
            {"id": 3, "orderId": 7200, "shopId": 1002, "productId": 601, "skuTitle": "ALL-USBC-1M",
             "status": "CANCELED", "date": ms(now - timedelta(days=1)), "sellPrice": 50000, "amount": 0,
             "amountReturns": 1, "cancelled": None, "commission": 0, "logisticDeliveryFee": 0},
            {"id": 4, "orderId": 7201, "shopId": 1002, "productId": 601, "skuTitle": "ALL-USBC-1M",
             "status": "PARTIALLY_CANCELLED", "date": ms(now - timedelta(days=1)), "dateIssued": None,
             "sellPrice": 50000, "amount": 2, "amountReturns": 0, "cancelled": None, "commission": 10000,
             "logisticDeliveryFee": 6000},
        ]
        self.expenses = [
            {"id": 50, "shopId": 1001, "name": "Оплата услуги логистики по заказу № 7100", "source": "Логистика",
             "paymentPrice": 8000, "amount": 1, "status": "CONFIRMED", "type": "OUTCOME",
             "dateService": (now - timedelta(days=1)).isoformat()},
            {"id": 51, "shopId": 1001, "name": "Хранение на складе", "source": "STORAGE", "paymentPrice": 5000,
             "amount": 1, "status": "CONFIRMED", "type": "OUTCOME",
             "dateService": (now - timedelta(days=1)).isoformat()},
            {"id": 52, "shopId": 1001, "name": "Продвижение товара", "source": "ADVERTISING", "paymentPrice": 20000,
             "amount": 1, "status": "CONFIRMED", "type": "OUTCOME",
             "dateService": (now - timedelta(days=2)).isoformat()},
            {"id": 53, "shopId": 1002, "name": "Хранение", "source": "STORAGE", "paymentPrice": 7000, "amount": 1,
             "status": "REFUNDED", "type": "OUTCOME", "dateService": (now - timedelta(days=2)).isoformat()},
        ]
        d5 = (now + timedelta(days=5)).replace(hour=5, minute=0, second=0, microsecond=0)  # 10:00 Ташкент
        self.fbo_invoices = {1001: [
            {"id": 3001, "invoiceNumber": 555001, "status": "CREATED",
             "invoiceStatus": {"value": "CREATED", "text": "Создана"}, "remainingAmountOfUpdates": 3,
             "totalToStock": 120, "totalAccepted": 0, "dateCreated": (now - timedelta(days=1)).isoformat(),
             "stock": {"id": 1, "title": "Склад Ташкент", "address": "г. Ташкент"},
             "timeSlotReservation": {"id": 9, "status": "RESERVED", "timeFrom": d5.isoformat(),
                                     "timeTo": (d5 + timedelta(hours=1)).isoformat()}},
        ]}
        self.calls: list[httpx.Request] = []

    def install(self, router):
        router.get(f"{BASE}/v1/shops").mock(side_effect=self._shops)
        router.get(url__regex=rf"{BASE}/v1/product/shop/\d+").mock(side_effect=self._products)
        router.get(f"{BASE}/v3/fbs/sku/stocks").mock(side_effect=self._stocks)
        router.get(f"{BASE}/v2/fbs/orders").mock(side_effect=self._orders)
        router.get(f"{BASE}/v1/finance/orders").mock(side_effect=self._finance)
        router.get(f"{BASE}/v1/finance/expenses").mock(side_effect=self._expenses)
        router.get(url__regex=rf"{BASE}/v1/shop/\d+/invoice(\?|$)").mock(side_effect=self._fbo_invoices)

    def _check(self, request):
        self.calls.append(request)
        if request.headers.get("Authorization") != "GOOD-KEY":
            return httpx.Response(403, text="RBAC: access denied")
        return None

    def _shops(self, request):
        return self._check(request) or httpx.Response(200, json=self.shops)

    def _products(self, request):
        if r := self._check(request):
            return r
        shop_id = int(request.url.path.rsplit("/", 1)[-1])
        page = int(request.url.params["page"])
        items = self.products.get(shop_id, []) if page == 0 else []
        return httpx.Response(200, json={"productList": items, "totalProductsAmount": len(items)})

    def _stocks(self, request):
        if r := self._check(request):
            return r
        cursor = int(request.url.params["skuIdFrom"])
        return httpx.Response(200, json=wrap({"skuAmountList": [s for s in self.stocks if s["skuId"] > cursor]}))

    def _shop_ids(self, request) -> set[int]:
        return {int(x) for x in request.url.params["shopIds"].split(",")}

    def _orders(self, request):
        if r := self._check(request):
            return r
        ids = self._shop_ids(request)
        assert int(request.url.params["dateFrom"]) < 10_000_000_000  # секунды
        page = int(request.url.params["page"])
        items = [o for o in self.fbs_orders if o["shopId"] in ids] if page == 0 else []
        return httpx.Response(200, json=wrap({"orders": items, "totalAmount": len(items)}))

    def _finance(self, request):
        if r := self._check(request):
            return r
        ids = self._shop_ids(request)
        frm, to = int(request.url.params["dateFrom"]), int(request.url.params["dateTo"])
        if frm < 10_000_000_000:  # имитируем API, ожидающий миллисекунды
            return httpx.Response(200, json={"orderItems": [], "totalElements": 0})
        page, size = int(request.url.params["page"]), int(request.url.params["size"])
        items = [i for i in self.finance if i["shopId"] in ids and frm <= i["date"] <= to]
        return httpx.Response(200, json={"orderItems": items[page * size:(page + 1) * size],
                                         "totalElements": len(items)})

    def _expenses(self, request):
        if r := self._check(request):
            return r
        ids = self._shop_ids(request)
        page = int(request.url.params["page"])
        items = [e for e in self.expenses if e["shopId"] in ids] if page == 0 else []
        return httpx.Response(200, json=wrap({"payments": items}))

    def _fbo_invoices(self, request):
        if r := self._check(request):
            return r
        shop_id = int(request.url.path.split("/")[-2])
        page = int(request.url.params["page"])
        return httpx.Response(200, json=self.fbo_invoices.get(shop_id, []) if page == 0 else [])
