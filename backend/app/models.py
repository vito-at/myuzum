"""Модели БД.

Деньги — BIGINT в сумах (UZS). Время — timestamptz (UTC), группировка по дням — Asia/Tashkent.
"""
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _now_col():
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Organization(Base):
    __tablename__ = "organizations"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = _now_col()


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    login: Mapped[str] = mapped_column(String(100), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    full_name: Mapped[str] = mapped_column(String(200), default="")
    role: Mapped[str] = mapped_column(String(20), default="manager")  # owner | manager
    telegram_chat_id: Mapped[int | None] = mapped_column(BigInteger)
    telegram_link_code: Mapped[str | None] = mapped_column(String(32), index=True)
    telegram_link_expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _now_col()


class ApiKey(Base):
    __tablename__ = "api_keys"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    token_encrypted: Mapped[str] = mapped_column(Text)
    token_hint: Mapped[str] = mapped_column(String(20), default="")  # последние 4 символа
    status: Mapped[str] = mapped_column(String(20), default="new")  # new | ok | error
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    # В каких единицах finance-методы принимают dateFrom/dateTo: "ms" | "s" (определяется автоматически)
    finance_date_unit: Mapped[str | None] = mapped_column(String(4))
    sync_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = _now_col()

    shops: Mapped[list["Shop"]] = relationship(back_populates="api_key")


class Shop(Base):
    __tablename__ = "shops"
    __table_args__ = (UniqueConstraint("org_id", "uzum_shop_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    api_key_id: Mapped[int] = mapped_column(ForeignKey("api_keys.id", ondelete="CASCADE"), index=True)
    uzum_shop_id: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str] = mapped_column(String(200))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = _now_col()

    api_key: Mapped[ApiKey] = relationship(back_populates="shops")


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (UniqueConstraint("shop_id", "uzum_product_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id", ondelete="CASCADE"), index=True)
    uzum_product_id: Mapped[int] = mapped_column(BigInteger)
    title: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str | None] = mapped_column(String(40))
    image_url: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = _now_col()


class Sku(Base):
    __tablename__ = "skus"
    __table_args__ = (UniqueConstraint("shop_id", "uzum_sku_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id", ondelete="CASCADE"), index=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"), index=True)
    uzum_sku_id: Mapped[int] = mapped_column(BigInteger, index=True)
    uzum_product_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    title: Mapped[str] = mapped_column(Text, default="")  # skuTitle
    full_title: Mapped[str | None] = mapped_column(Text)
    product_title: Mapped[str | None] = mapped_column(Text)
    barcode: Mapped[str | None] = mapped_column(String(64))
    article: Mapped[str | None] = mapped_column(String(200))
    seller_sku_code: Mapped[str | None] = mapped_column(String(200), index=True)
    price: Mapped[int | None] = mapped_column(BigInteger)
    image_url: Mapped[str | None] = mapped_column(Text)
    qty_fbo: Mapped[int] = mapped_column(Integer, default=0)  # quantityActive — на складе Uzum
    qty_fbs: Mapped[int] = mapped_column(Integer, default=0)  # остаток FBS/DBS
    qty_pending: Mapped[int] = mapped_column(Integer, default=0)
    qty_defected: Mapped[int] = mapped_column(Integer, default=0)
    qty_missing: Mapped[int] = mapped_column(Integer, default=0)
    uzum_avg_daily_sales: Mapped[float | None] = mapped_column()
    paid_storage_amount: Mapped[int | None] = mapped_column(BigInteger)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    # Индивидуальный срок поставки (дни); если пусто — из настроек
    lead_time_days: Mapped[int | None] = mapped_column(Integer)
    updated_at: Mapped[datetime] = _now_col()


class StockSnapshot(Base):
    __tablename__ = "stock_snapshots"
    sku_id: Mapped[int] = mapped_column(ForeignKey("skus.id", ondelete="CASCADE"), primary_key=True)
    snap_date: Mapped[date] = mapped_column(Date, primary_key=True)
    qty_fbo: Mapped[int] = mapped_column(Integer, default=0)
    qty_fbs: Mapped[int] = mapped_column(Integer, default=0)


# ---------- Себестоимость (FIFO по партиям) ----------


class PurchaseBatch(Base):
    __tablename__ = "purchase_batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    arrived_at: Mapped[date] = mapped_column(Date)
    # Доп. расходы на всю партию (доставка, таможня и пр.) — распределяются по штукам
    extra_cost_uzs: Mapped[int] = mapped_column(BigInteger, default=0)
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now_col()

    items: Mapped[list["PurchaseBatchItem"]] = relationship(
        back_populates="batch", cascade="all, delete-orphan", order_by="PurchaseBatchItem.id"
    )


class PurchaseBatchItem(Base):
    __tablename__ = "purchase_batch_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(ForeignKey("purchase_batches.id", ondelete="CASCADE"), index=True)
    sku_id: Mapped[int] = mapped_column(ForeignKey("skus.id", ondelete="CASCADE"), index=True)
    qty: Mapped[int] = mapped_column(Integer)
    unit_cost_uzs: Mapped[int] = mapped_column(BigInteger)  # вводит владелец
    unit_extra_uzs: Mapped[int] = mapped_column(BigInteger, default=0)  # доля доп. расходов партии
    qty_remaining: Mapped[int] = mapped_column(Integer, default=0)  # пересчитывается FIFO

    batch: Mapped[PurchaseBatch] = relationship(back_populates="items")

    @property
    def landed_unit_cost(self) -> int:
        return self.unit_cost_uzs + self.unit_extra_uzs


# ---------- Продажи ----------


class Sale(Base):
    """Позиция заказа из GET /v1/finance/orders (все схемы: FBO, FBS, DBS)."""

    __tablename__ = "sales"
    __table_args__ = (UniqueConstraint("shop_id", "uzum_item_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id", ondelete="CASCADE"), index=True)
    uzum_item_id: Mapped[int] = mapped_column(BigInteger)
    uzum_order_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    uzum_product_id: Mapped[int | None] = mapped_column(BigInteger)
    sku_id: Mapped[int | None] = mapped_column(ForeignKey("skus.id", ondelete="SET NULL"), index=True)
    sku_title: Mapped[str | None] = mapped_column(Text)
    product_title: Mapped[str | None] = mapped_column(Text)
    seller_sku_code: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(30))  # TO_WITHDRAW | PROCESSING | CANCELED | PARTIALLY_CANCELLED
    sale_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)  # дата заказа
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # дата выдачи
    seller_price: Mapped[int] = mapped_column(BigInteger, default=0)  # цена за единицу
    qty: Mapped[int] = mapped_column(Integer, default=0)
    qty_returned: Mapped[int] = mapped_column(Integer, default=0)
    qty_cancelled: Mapped[int] = mapped_column(Integer, default=0)
    commission: Mapped[int] = mapped_column(BigInteger, default=0)
    logistic_fee: Mapped[int] = mapped_column(BigInteger, default=0)
    seller_profit: Mapped[int | None] = mapped_column(BigInteger)
    withdrawn_profit: Mapped[int | None] = mapped_column(BigInteger)
    return_cause: Mapped[str | None] = mapped_column(Text)
    # FIFO-себестоимость отгруженных единиц (qty - qty_cancelled), null — нет данных о партиях
    cogs_uzs: Mapped[int | None] = mapped_column(BigInteger)
    cogs_estimated: Mapped[bool] = mapped_column(Boolean, default=False)
    raw: Mapped[dict] = mapped_column(JSONB, default=dict)
    first_seen_at: Mapped[datetime] = _now_col()
    updated_at: Mapped[datetime] = _now_col()


class SaleReturn(Base):
    """Событие возврата. Возвраты считаются по дате возврата, дата заказа показывается рядом."""

    __tablename__ = "sale_returns"
    id: Mapped[int] = mapped_column(primary_key=True)
    sale_id: Mapped[int] = mapped_column(ForeignKey("sales.id", ondelete="CASCADE"), index=True)
    qty: Mapped[int] = mapped_column(Integer)
    return_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    # exact — дата из заказа FBS (returnDate); detected — момент, когда синк увидел возврат;
    # initial — возврат уже был при первой загрузке, точная дата неизвестна
    date_source: Mapped[str] = mapped_column(String(20), default="detected")
    cause: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now_col()


class FbsOrder(Base):
    """Заказ FBS/DBS из GET /v2/fbs/orders."""

    __tablename__ = "fbs_orders"
    __table_args__ = (UniqueConstraint("shop_id", "uzum_order_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id", ondelete="CASCADE"), index=True)
    uzum_order_id: Mapped[int] = mapped_column(BigInteger, index=True)
    scheme: Mapped[str | None] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(40), index=True)
    date_created: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    accept_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    deliver_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivery_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    date_cancelled: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    return_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    price: Mapped[int | None] = mapped_column(BigInteger)
    status_changed_at: Mapped[datetime] = _now_col()
    raw: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = _now_col()


# ---------- Расходы ----------


class UzumExpense(Base):
    """Расход из GET /v1/finance/expenses."""

    __tablename__ = "uzum_expenses"
    __table_args__ = (UniqueConstraint("shop_id", "uzum_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id", ondelete="CASCADE"), index=True)
    uzum_id: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(30), default="other")  # storage | ads | fine | logistics | other
    amount_uzs: Mapped[int] = mapped_column(BigInteger, default=0)  # paymentPrice
    qty: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str | None] = mapped_column(String(20))
    type: Mapped[str | None] = mapped_column(String(10))  # OUTCOME | INCOME
    service_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    raw: Mapped[dict] = mapped_column(JSONB, default=dict)


class ManualExpense(Base):
    """Ручные расходы: реклама в Instagram, упаковка и т.п."""

    __tablename__ = "manual_expenses"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    shop_id: Mapped[int | None] = mapped_column(ForeignKey("shops.id", ondelete="CASCADE"), index=True)
    spent_on: Mapped[date] = mapped_column(Date, index=True)
    category: Mapped[str] = mapped_column(String(30))  # ads_instagram | ads_other | packaging | salary | other
    amount_uzs: Mapped[int] = mapped_column(BigInteger)
    comment: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _now_col()


# ---------- Служебное ----------


class SyncRun(Base):
    __tablename__ = "sync_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    api_key_id: Mapped[int] = mapped_column(ForeignKey("api_keys.id", ondelete="CASCADE"), index=True)
    shop_id: Mapped[int | None] = mapped_column(ForeignKey("shops.id", ondelete="CASCADE"))
    entity: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(20), default="running")  # running | ok | error
    rows: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = _now_col()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# ---------- FBO-поставки и охота за слотами ----------


class FboInvoice(Base):
    """Накладная FBO-поставки из GET /v1/shop/{shopId}/invoice (только чтение, официальный API)."""

    __tablename__ = "fbo_invoices"
    __table_args__ = (UniqueConstraint("shop_id", "uzum_invoice_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id", ondelete="CASCADE"), index=True)
    uzum_invoice_id: Mapped[int] = mapped_column(BigInteger)
    invoice_number: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str | None] = mapped_column(String(60))
    status_text: Mapped[str | None] = mapped_column(Text)
    stock_title: Mapped[str | None] = mapped_column(Text)
    stock_address: Mapped[str | None] = mapped_column(Text)
    slot_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    slot_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    slot_status: Mapped[str | None] = mapped_column(String(20))  # RESERVED | CANCELED
    remaining_updates: Mapped[int | None] = mapped_column(Integer)  # сколько раз ещё можно менять
    total_to_stock: Mapped[int | None] = mapped_column(Integer)
    total_accepted: Mapped[int | None] = mapped_column(Integer)
    date_created: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    raw: Mapped[dict] = mapped_column(JSONB, default=dict)
    updated_at: Mapped[datetime] = _now_col()


class SlotHunt(Base):
    """Задание: перенести поставку на слот в нужном окне дат/времени, как только он появится."""

    __tablename__ = "slot_hunts"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    invoice_id: Mapped[int] = mapped_column(ForeignKey("fbo_invoices.id", ondelete="CASCADE"), index=True)
    date_from: Mapped[date] = mapped_column(Date)
    date_to: Mapped[date] = mapped_column(Date)
    time_from: Mapped[str | None] = mapped_column(String(5))  # "09:00" по Ташкенту
    time_to: Mapped[str | None] = mapped_column(String(5))  # "14:00"
    # active | paused | done | failed | cancelled
    status: Mapped[str] = mapped_column(String(20), default="active", index=True)
    status_reason: Mapped[str | None] = mapped_column(Text)
    checks: Mapped[int] = mapped_column(Integer, default=0)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    error_streak: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # одинаковых ошибок подряд
    # что кабинет показал роботу в последний раз: {"at", "count", "slots": [[from_ms, to_ms], ...]}
    last_seen: Mapped[dict | None] = mapped_column(JSONB)
    booked_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    booked_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = _now_col()


class SlotHuntEvent(Base):
    __tablename__ = "slot_hunt_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    hunt_id: Mapped[int] = mapped_column(ForeignKey("slot_hunts.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30))  # created | slot_seen | booked | error | done | ...
    message: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _now_col()
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # отправлено в Telegram


class ExtensionClient(Base):
    """Расширение Chrome «робот слотов» на компьютере продавца. Ключ хранится только в виде хеша."""

    __tablename__ = "extension_clients"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), unique=True)
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    key_hint: Mapped[str] = mapped_column(String(12), default="")
    version: Mapped[str | None] = mapped_column(String(20))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    token_ok: Mapped[bool] = mapped_column(Boolean, default=False)  # расширение видит вход в кабинет
    tab_open: Mapped[bool] = mapped_column(Boolean, default=False)  # открыта вкладка seller.uzum.uz
    message: Mapped[str | None] = mapped_column(Text)
    # форматы запросов слотов, перенятые у кабинета: {"<shop>|get": {"path", "body", "at"}, ...}
    learned: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    created_at: Mapped[datetime] = _now_col()


class TelegramBot(Base):
    """Telegram-бот продавца для уведомлений. Токен — от @BotFather, хранится зашифрованным."""

    __tablename__ = "telegram_bots"
    id: Mapped[int] = mapped_column(primary_key=True)
    org_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), unique=True)
    token_encrypted: Mapped[str] = mapped_column(Text)
    username: Mapped[str] = mapped_column(String(64))
    updates_offset: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text)
    last_daily_report: Mapped[date | None] = mapped_column(Date)  # чтобы отчёт за день ушёл один раз
    created_at: Mapped[datetime] = _now_col()
