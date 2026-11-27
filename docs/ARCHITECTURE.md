# Pixelon Seller Analytics — план архитектуры (черновик v0.1, ждёт одобрения)

Система учёта продаж, себестоимости и прибыли для магазинов на Uzum Market.
Мультимагазинная и мультипродавцовая (multi-tenant) с первого дня.

Снимок Swagger, на котором основан план: [`docs/uzum/openapi-2026-11-27.json`](uzum/openapi-2026-11-27.json)
(источник: `https://api-seller.uzum.uz/api/seller-openapi/swagger/api-docs`, OpenAPI 3.0, «Uzum market seller openapi 1.0.0»).

---

## 1. Что реально даёт Uzum Seller OpenAPI

Базовый URL: `https://api-seller.uzum.uz/api/seller-openapi/`
Авторизация: заголовок `Authorization: <API_KEY>` **без** `Bearer`.
Лимиты: в ответах заголовки `X-RateLimit-Remaining`, `X-RateLimit-Replenish-Rate`,
`X-RateLimit-Burst-Capacity`, `X-RateLimit-Requested-Tokens`, `X-RateLimit-Limit-Per-Day`,
`X-RateLimit-Remaining-Per-Day` (token bucket + дневной лимит). Конкретные числа в спеке не указаны —
читаем их из заголовков в рантайме.

### Методы, которые будем использовать (только чтение)

| Данные | Метод | Важное |
|---|---|---|
| Магазины | `GET /v1/shops` | `[{id, name}]` — все магазины, доступные ключу |
| Товары, SKU, FBO-остатки | `GET /v1/product/shop/{shopId}?page&size` | `skuList[]`: `skuId, barcode, article, sellerSkuCode, price, purchasePrice, quantityActive` (на складе Uzum), `quantityFbs, quantitySold, quantityReturned, quantityDefected, quantityPending, quantityMissing, avgdsales, turnover, paidStorageAmount, commission, ikpu` |
| FBS/DBS-остатки | `GET /v3/fbs/sku/stocks?skuIdFrom&size≤100` | курсорная пагинация по `skuId`; `amount, fbsLinked, dbsLinked` |
| Заказы FBS/DBS | `GET /v2/fbs/orders?shopIds&status&scheme&dateFrom&dateTo&page&size≤50` | даты — **Unix секунды**; статусы `CREATED, PACKING, PENDING_DELIVERY, DELIVERING, DELIVERED, ACCEPTED_AT_DP, DELIVERED_TO_CUSTOMER_DELIVERY_POINT, COMPLETED, CANCELED, PENDING_CANCELLATION, RETURNED`; есть `acceptUntil, deliverUntil, dateCancelled, cancelReason, returnDate`, позиции с `commission, logisticDeliveryFee, sellerProfit` |
| Кол-во заказов | `GET /v2/fbs/orders/count` | для быстрых счётчиков |
| Заказ по ID | `GET /v1/fbs/order/{orderId}` | дозагрузка деталей |
| **Продажи (финансы) — все схемы, включая FBO** | `GET /v1/finance/orders?shopIds&dateFrom&dateTo&statuses&group=false&page&size` | позиции: `id, orderId, date (ms), dateIssued (ms), status (TO_WITHDRAW/PROCESSING/CANCELED/PARTIALLY_CANCELLED), productId, skuTitle, sellerSkuCode, sellerPrice, amount, amountReturns, commission, logisticDeliveryFee, sellerProfit, withdrawnProfit, purchasePrice, cancelled, returnCause` → **главный источник для прибыли** |
| Расходы продавца | `GET /v1/finance/expenses?shopIds&dateFrom&dateTo&sources&page&size` | `name, source, paymentPrice, amount, status, type (OUTCOME/INCOME), dateService` → хранение, реклама/продвижение, штрафы и т.п. (значения `source` проверим на живых данных) |
| Возвраты | `GET /v1/return?page&size≤50`, `GET /v1/shop/{shopId}/return/{returnId}` | тип `DEFECTED/RETURN/FBS`, позиции по `skuId` |
| FBO-поставки | `GET /v1/shop/{shopId}/invoice`, `.../invoice/products?invoiceId` | что и когда принято на склад Uzum — удобно связывать с партиями из Китая |
| Причины возвратов | `GET /v1/fbs/order/return-reasons` | справочник |

Методы записи (`sendPriceData`, `POST /v2/fbs/sku/stocks`, confirm/cancel заказов, накладные FBS)
в MVP **не используем** — система только читает. Ключа «только чтение» достаточно.

### Чего через API нет (или не гарантировано) → импорт Excel из кабинета

| Чего нет | Запасной вариант |
|---|---|
| Список FBO-заказов по статусам (зависшие FBO) | FBO видим только через `finance/orders` (статусы финансовые) |
| Разбивка рекламы по кампаниям/товарам | если `finance/expenses` отдаёт рекламу только суммой — импорт отчёта по рекламе (xlsx) или ручной ввод |
| Детальное платное хранение по SKU по дням | есть `paidStorageAmount` в карточке SKU и суммы в `expenses`; детально — импорт xlsx |
| Акты/выплаты (сверка с банком) | импорт финансового отчёта xlsx |
| История глубже, чем отдаёт API | разовый импорт старых выгрузок |

Импорт: загрузка `.xlsx` → предпросмотр → сопоставление колонок (шаблон запоминается) → upsert
с дедупликацией по ID заказа/позиции. Конкретные шаблоны сделаем по вашим реальным файлам.

### Что проверим на живом ключе в первый же день
1. В каких единицах `dateFrom/dateTo` у `finance/orders` и `finance/expenses` (сек или мс — в спеке не указано, у FBS-заказов — секунды).
2. `sellerPrice` — цена за единицу или за позицию; как считается `sellerProfit` (сверим: `sellerPrice×amount − commission − logisticDeliveryFee`).
3. Реальные значения `source` в расходах (реклама, хранение, штрафы…).
4. Сколько дней истории отдаёт `finance/orders` и реальные лимиты из заголовков.

---

## 2. Стек

| Слой | Выбор | Почему |
|---|---|---|
| Backend API | **Python 3.12 + FastAPI**, SQLAlchemy 2 (async), Alembic, Pydantic v2 | быстрый в разработке, типизированный, отлично подходит для интеграций и расчётов; openpyxl/pandas для Excel |
| БД | **PostgreSQL 16** | деньги в `BIGINT` (сумы целые), `NUMERIC` для курсов, JSONB для сырых ответов, оконные функции для отчётов |
| Фоновые задачи | отдельный контейнер **worker** с APScheduler + Redis-lock | синк по расписанию, ретраи, отчёты в 21:00 Asia/Tashkent; проще Celery для одного VPS, легко вынести позже |
| HTTP-клиент Uzum | httpx + tenacity | token-bucket по ключу с учётом `X-RateLimit-*`, ретраи 429/5xx с экспонентой и jitter |
| Telegram-бот | aiogram 3 (в контейнере worker/bot) | команды /today /week /month /stock, ежедневный отчёт |
| Frontend | **Next.js (App Router) + TypeScript + Tailwind + shadcn/ui + Recharts** | адаптив под телефон, русский интерфейс, нормальные графики; можно поставить как PWA на телефон |
| Прокси/HTTPS | Caddy | автоматический Let's Encrypt |
| Запуск | docker-compose: `db, redis, api, worker, bot, web, caddy` | один `docker compose up -d` на VPS |

Секреты: `.env` (пароль БД, `APP_SECRET`, `FERNET_KEY`, токен бота). API-ключи Uzum вводятся в интерфейсе
и хранятся **зашифрованными** (Fernet/AES), расшифровываются только в worker. В логах ключ маскируется.

Время: в БД всё в `timestamptz` (UTC), все группировки «по дням» — `AT TIME ZONE 'Asia/Tashkent'`.
Деньги: UZS, целые числа; валюта закупки + курс хранятся отдельно.

---

## 3. Архитектура

```
 Uzum Seller API ──► worker (синк по расписанию, rate-limit, ретраи, логи sync_runs)
                         │ upsert
                         ▼
                    PostgreSQL ◄── api (FastAPI: auth, CRUD себестоимости, отчёты, Excel)
                         ▲                      ▲
                         │                      │ REST/JSON
                    bot (Telegram) ─────────────┘          web (Next.js) ◄── браузер/телефон
```

Мультиарендность: `organization` (продавец) → `api_keys` → `shops`. Все запросы фильтруются по `org_id`.
Сейчас одна организация «Pixelon», два магазина; позже — другие продавцы без переделки схемы.

### Расписание синхронизации (на каждый магазин)
| Сущность | Частота | Окно |
|---|---|---|
| Магазины | раз в сутки + по кнопке | — |
| Товары/SKU + FBO-остатки | каждые 30 мин | полный обход |
| FBS-остатки | каждые 30 мин | полный обход по курсору |
| FBS/DBS-заказы | каждые 10 мин | последние 14 дней + все незакрытые |
| Финансы: продажи | каждые 30 мин | скользящее окно 45 дней (статусы меняются PROCESSING→TO_WITHDRAW, возвраты); ночью — 90 дней |
| Расходы | каждый час | скользящие 60 дней |
| Возвраты, FBO-поставки | каждые 2 часа | новые + незакрытые |
| Снимок остатков | ежедневно 23:55 | для истории и скорости продаж |

Все загрузки — идемпотентный upsert по ID Uzum. Каждый запуск пишется в `sync_runs` (статус, кол-во строк,
ошибка, X-Request-Id). 401/403 → ключ помечается «ошибка», алерт владельцу.

---

## 4. Схема БД (основные таблицы)

**Доступ и арендаторы**
- `organizations(id, name, created_at)`
- `users(id, org_id, login, password_hash, role [owner|manager], telegram_chat_id, is_active)`
- `api_keys(id, org_id, title, token_encrypted, status, last_ok_at, last_error)`
- `shops(id, org_id, api_key_id, uzum_shop_id, name, is_active, sync_enabled)`

**Каталог**
- `master_products(id, org_id, name, own_sku_code, lead_time_days, safety_days)` — «мой товар», один и тот же чехол в двух магазинах
- `products(id, shop_id, uzum_product_id, title, category, status, image_url, raw jsonb)`
- `skus(id, shop_id, product_id, uzum_sku_id, master_product_id?, title, barcode, article, seller_sku_code, price, ikpu, archived)`
- `stock_snapshots(sku_id, snap_date, qty_fbo, qty_fbs, qty_pending, qty_defected, qty_missing, uzum_avg_daily_sales)` PK (sku_id, snap_date)

**Себестоимость**
- `purchase_batches(id, org_id, title, supplier, ordered_at, arrived_at, currency [CNY|USD|UZS], fx_rate_uzs, shipping_total_uzs, customs_total_uzs, other_total_uzs, allocation [by_qty|by_value|by_weight], notes)`
- `purchase_batch_items(id, batch_id, master_product_id|sku_id, qty, unit_price_ccy, unit_shipping_uzs, unit_other_uzs, unit_cost_uzs /*вычисляется*/)`
- `sku_cost_history(master_product_id, valid_from, unit_cost_uzs, source_batch_id)` — себестоимость, действующая на дату продажи
- `fx_rates(date, currency, rate)` — вручную (опционально авто с cbu.uz)

**Продажи и заказы**
- `fbs_orders(id, shop_id, uzum_order_id, scheme, status, date_created, accept_until, deliver_until, delivering_date, delivery_date, completed_date, date_cancelled, return_date, cancel_reason, price, raw jsonb, updated_at)`
- `fbs_order_items(id, order_id, uzum_item_id, sku/product refs, seller_price, amount, commission, logistic_fee, ...)`
- `sales(id, shop_id, uzum_item_id UNIQUE, uzum_order_id, product_id, sku_id?, sale_at, issued_at, status, seller_price, qty, qty_returned, qty_cancelled, commission, logistic_fee, seller_profit, withdrawn_profit, return_cause, raw jsonb)` — факт-таблица из `finance/orders`
- `returns(id, shop_id?, uzum_return_id, type, status, created_at, completed_at, raw)` + `return_items(return_id, sku_id, qty, packed_qty)`
- `fbo_invoices(...)` + `fbo_invoice_items(...)`

**Расходы**
- `uzum_expenses(id, shop_id, uzum_id UNIQUE, source, name, category, amount_uzs, qty, status, type, service_at, raw)`
- `expense_categories(source → category: ads|storage|fine|logistics|other)` — маппинг
- `manual_expenses(id, org_id, shop_id?, date, category, amount_uzs, comment)` — внешняя реклама, упаковка, зарплаты и т.д.

**Аналитика и сервис**
- `daily_sku_metrics(date, shop_id, sku_id, units, revenue, commission, logistics, cogs, returns_units, gross_profit)` — пересчитывается после каждого синка за затронутые дни
- `daily_shop_metrics(date, shop_id, revenue, commission, logistics, storage, ads, other, cogs, net_profit, orders, units)`
- `sync_runs(id, shop_id, entity, started_at, finished_at, status, rows, error, request_id)`
- `alert_rules`, `notifications_log`, `import_jobs(file, template, status, rows, errors)`, `audit_log`

### Формула прибыли
```
Выручка          = Σ sellerPrice × (qty − qty_returned − qty_cancelled)
− Комиссия Uzum  = Σ commission
− Логистика      = Σ logisticDeliveryFee
− Себестоимость  = Σ unit_cost_uzs(на дату продажи) × чистые штуки
= Валовая прибыль (по товару)
− Хранение, реклама, штрафы (uzum_expenses) − ручные расходы
= Чистая прибыль (по магазину/периоду; на товар — распределение пропорционально выручке, опционально)
Маржинальность = чистая прибыль / выручка
```
Сверяем с `sellerProfit` от Uzum — расхождения показываем как «требует проверки».

---

## 5. API нашего backend (основное)
- `POST /auth/login`, `GET /auth/me`
- `GET/POST /shops`, `POST /api-keys` (проверка ключа через `/v1/shops`), `POST /shops/{id}/sync`
- `GET /dashboard?shop_id&from&to&granularity=day|week|month`
- `GET /products`, `GET /products/{id}` (продажи, остатки, прогноз)
- `GET/POST/PUT /batches`, `/batches/{id}/items`, `GET /costs` (таблица себестоимости)
- `GET /stock` (остатки + дни до конца + рекомендация заказа)
- `GET /orders/problems` (зависшие, отменённые, возвраты)
- `GET/POST /expenses/manual`
- `GET /reports/*.xlsx` (экспорт), `POST /imports` (импорт Excel)
- `GET /sync/status`

Роль `manager`: поля себестоимости/прибыли/маржи вырезаются на уровне API (не только скрываются в UI).

---

## 6. Ключевая логика

**Остатки и прогноз.** `всего = FBO + FBS`. Скорость = продажи (штук/день) за 14 и 30 дней по `sales`
(с учётом дней без остатка), запасной вариант — `avgdsales` от Uzum.
`дней хватит = всего / скорость`. Алерт «пора заказывать», если
`дней хватит ≤ срок поставки из Китая + страховой запас`. Рекомендуемое кол-во =
`скорость × (срок поставки + период покрытия) − всего − в пути`.

**Проблемные заказы.**
- FBS: `CREATED` после `acceptUntil`; `PACKING/PENDING_DELIVERY` после `deliverUntil`; `PENDING_CANCELLATION`; висит в одном статусе дольше N дней.
- Отменённые: `CANCELED` (FBS) и `CANCELED/PARTIALLY_CANCELLED` (finance).
- Возвраты: `amountReturns > 0`, `RETURNED`, накладные возврата, `returnCause`.

**Telegram 21:00 (Asia/Tashkent).** Заказы, штуки, выручка, прибыль за день (владельцу), Δ к вчера и
к тому же дню прошлой недели, ТОП-5 товаров, товары на исходе, ошибки синка. Команды: `/today /week /month /stock`.
Привязка чата по одноразовому коду из веб-интерфейса; менеджер получает отчёт без прибыли.

---

## 7. Этапы

| Этап | Содержание | Результат |
|---|---|---|
| **0. Каркас** (1–2 дня) | репо, docker-compose, БД+миграции, логин владельца, CI-линтеры | открывается веб, можно войти |
| **1. MVP** | подключение ключа и магазинов; синк товаров/SKU/остатков, FBS-заказов, финансовых продаж, расходов; партии и себестоимость; расчёт прибыли; дашборд (выручка, прибыль, маржа, заказы, ТОП/анти-ТОП, графики, фильтры); страница статуса синка | видно реальную прибыль по обоим магазинам |
| **2. Бот и алерты** | Telegram-отчёт 21:00 + команды; прогноз остатков и алерты «пора заказывать»; проблемные заказы | ежедневный отчёт в телефоне |
| **3. Роли и отчёты** | роль менеджера; экспорт Excel; импорт Excel из кабинета; возвраты подробно; ручные расходы | можно дать доступ сотруднику |
| **4. Продукт** | регистрация новых продавцов, тарифы, админка, бэкапы S3, мониторинг | SaaS от Pixelon |

После каждого этапа: что сделано / как проверить / что дальше.

## 8. Деплой (кратко, подробная инструкция — в этапе 0)
VPS Ubuntu 22.04+/24.04, 2 vCPU / 4 GB RAM / 40 GB SSD; Docker + compose plugin; домен → A-запись на VPS;
`git clone`, `cp .env.example .env`, заполнить; `docker compose up -d`; Caddy выпускает HTTPS сам.
Ежедневный `pg_dump` с ротацией (+ опционально выгрузка в S3).

---

## 9. Принятые решения (ответы владельца, 27.11.2026)
| Вопрос | Решение |
|---|---|
| Схема | FBO и FBS одновременно |
| Ключи | один API-ключ на оба магазина; товары в магазинах разные → общий «мой товар» пока не нужен |
| День продажи | по дате заказа; отдельно показываем «ещё не выдано» |
| Возвраты | по дате возврата, рядом — дата заказа. Точная дата есть для FBS (`returnDate`); для FBO — дата, когда синхронизация увидела рост `amountReturns` |
| Себестоимость | FIFO по партиям, цена за штуку вводится в сумах; доп. расходы партии делятся по штукам |
| Реклама | Uzum — из `finance/expenses`; Instagram — ручной расход |
| Срок поставки | 25 дней (+7 дней страхового запаса), можно переопределить для отдельного SKU |
| Telegram-отчёт | только владельцу |

## 10. Что проверить на живом ключе (нельзя было проверить без доступа)
1. `finance_date_unit` у ключа (Настройки → журнал/БД): система сама определяет, в чём `finance/orders` ждёт даты: мс или секунды.
2. Совпадает ли «Выручка − Комиссия − Логистика» по позиции с `sellerProfit` Uzum. Если `sellerPrice` окажется ценой за всю позицию, а не за штуку, правка в одном месте: `app/services/reports.py`.
3. Реальные значения `source` в расходах: категории (хранение/реклама/штрафы) определяются по ключевым словам в `app/sync/service.py → EXPENSE_RULES`.
4. Совпадение позиций продаж с SKU: в финансовом отчёте нет `skuId`, сопоставляем по `sellerSkuCode` → `skuTitle` → единственному SKU товара. Несопоставленные продажи видны на дашборде как «нет себестоимости».
