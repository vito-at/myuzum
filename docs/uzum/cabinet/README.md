# Внутренние запросы кабинета продавца Uzum (seller.uzum.uz)

Записано из браузера 29.11.2026 (сборка фронтенда `uzum-seller-frontend@2.108.0`).
Это **не** официальный Seller OpenAPI. Методы недокументированные и могут измениться без предупреждения.
Используются только роботом слотов FBO-поставок (`backend/app/uzum/cabinet.py`).

## Авторизация
- Хост: `https://api-seller.uzum.uz/api`
- Токен входа в кабинет передаётся в заголовке `Authorization: Bearer <token>`. Chrome вырезает его из экспорта HAR, поэтому заголовок записи не виден, но сервер объявляет его в `access-control-allow-headers`.
- Проверка токена: `POST /auth/seller/check_token`, тело `application/x-www-form-urlencoded` `token=<token>`.
  Ответ: `active`, `exp` (секунд до истечения; в записи 2 600 000 ≈ 30 дней), `sellerId`, `firstName`,
  `authorities`, `permissions` (права по ID магазинов: `INVOICE_READ`, `INVOICE_UPDATE`, …).
- Процесс входа (телефон → код) не записан. Робот работает на вставленном вручную токене и при 401/403 просит заменить его.

## Магазины
`GET /seller/shop/` → `[{id, shopTitle, skuTitle, urlTitle, …}]`

## FBO-поставки (накладные)
`GET /seller/shop/{shopId}/invoice?page=0&size=20` → массив накладных. Структура как у официального
`GET /v1/shop/{shopId}/invoice`, но даты слота в Unix-миллисекундах:
```json
{
  "id": 4277741, "invoiceNumber": 1100042777416,
  "invoiceStatus": {"value": "CREATED", "text": "Создана"},
  "timeSlotReservation": {"id": 79308860, "status": "RESERVED",
                          "timeFrom": 1798776000000, "timeTo": 1798819200000},
  "remainingAmountOfUpdates": 2,
  "stock": {"id": 34, "title": "Фулфилмент центр", "poolSource": "FULLFILMENT", "timeFrom": "06:00", "timeTo": "23:59"}
}
```

## Свободные слоты
`POST /seller/shop/{shopId}/v2/invoice/time-slot/get`
```json
{"invoiceIds": [4277741], "poolSource": "FULLFILMENT", "timeFrom": 1795984519834}
```
`timeFrom` — текущий момент в мс. Ответ:
```json
{"payload": {"timeSlots": [{"timeFrom": 1825041600000, "timeTo": 1825084800000}]}, "timestamp": "…"}
```
Слот на складе «Фулфилмент центр» — целый день 09:00–21:00 по Ташкенту. ID у слота нет: слот задаётся временем начала.

## Перенос поставки на слот
`POST /seller/shop/{shopId}/v2/invoice/time-slot/set`
```json
{"timeFrom": 1825041600000, "invoiceIds": [4277741], "stockId": 34, "poolSource": "FULLFILMENT"}
```
Ответ: `{"payload": [<накладная с новым timeSlotReservation>]}`. Робот считает перенос успешным, только если
`timeSlotReservation.timeFrom` в ответе равен выбранному слоту.

**Лимит изменений:** каждый перенос уменьшает `remainingAmountOfUpdates` (было 2, стало 1). На 0 менять поставку больше нельзя,
поэтому робот переносит поставку один раз, сразу на первый подходящий слот.
