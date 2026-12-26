"""Экспорт отчётов в Excel: сводка, динамика, товары, расходы, остатки, проблемные заказы."""
from datetime import date, datetime
from io import BytesIO
from urllib.parse import quote

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.config import get_settings
from app.deps import SessionDep, UserDep
from app.models import Shop
from app.routers.reports import dashboard, period, problems
from app.services.stock import stock_table

router = APIRouter(prefix="/api", tags=["export"])

MONEY = '#,##0 "сум"'
HEAD = Font(bold=True, color="FFFFFF")
HEAD_FILL = PatternFill("solid", fgColor="7C3AED")
STATES = {"out": "Нет в наличии", "reorder": "Пора заказывать", "soon": "Скоро заказывать",
          "ok": "В норме", "no_sales": "Нет продаж"}


def _local(v):
    if isinstance(v, datetime):
        return v.astimezone(get_settings().tz).replace(tzinfo=None)
    return v


def _sheet(wb: Workbook, title: str, cols: list[tuple], rows: list[dict], owner: bool):
    """cols: (заголовок, ключ или функция, формат, только_владельцу)."""
    cols = [c for c in cols if owner or not (len(c) > 3 and c[3])]
    ws = wb.create_sheet(title)
    ws.append([c[0] for c in cols])
    for cell in ws[1]:
        cell.font, cell.fill = HEAD, HEAD_FILL
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    for r in rows:
        ws.append([_local(c[1](r) if callable(c[1]) else r.get(c[1])) for c in cols])
    for i, c in enumerate(cols, start=1):
        fmt = c[2] if len(c) > 2 else None
        letter = get_column_letter(i)
        width = max([len(str(c[0]))] + [len(str(ws.cell(row=j, column=i).value or ""))
                                         for j in range(2, min(ws.max_row, 200) + 1)])
        ws.column_dimensions[letter].width = min(60, max(10, width + 2))
        if fmt:
            for j in range(2, ws.max_row + 1):
                ws.cell(row=j, column=i).number_format = fmt
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    return ws


@router.get("/export.xlsx")
async def export_xlsx(user: UserDep, session: SessionDep, shop_id: int | None = None,
                      date_from: date | None = None, date_to: date | None = None):
    d_from, d_to = period(date_from, date_to)
    owner = user.role == "owner"
    data = await dashboard(user, session, shop_id, d_from, d_to, "day")
    shops = {s.id: s.name for s in (await session.execute(
        Shop.__table__.select().where(Shop.org_id == user.org_id))).all()}
    shop_name = shops.get(shop_id, "Все магазины") if shop_id else "Все магазины"
    s = data["summary"]

    wb = Workbook()
    ws = wb.active
    ws.title = "Сводка"
    ws.append(["MyUzum — отчёт", f"{shop_name}, {d_from:%d.%m.%Y}–{d_to:%d.%m.%Y}"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([])
    lines = [
        ("Заказов", s["orders"], None), ("Продано, шт", s["units"], None),
        ("Выручка (Uzum уже вычел возвраты и отмены)", s["revenue"], MONEY),
        ("Комиссия Uzum", s["commission"], MONEY), ("Логистика", s["logistics"], MONEY),
        ("Себестоимость", s.get("cogs"), MONEY, True), ("Валовая прибыль", s.get("gross_profit"), MONEY, True),
        ("Расходы Uzum (хранение, реклама, штрафы)", s["expenses_uzum"], MONEY),
        ("Свои расходы (реклама в Instagram и т.п.)", s["expenses_manual"], MONEY),
        ("Чистая прибыль", s.get("net_profit"), MONEY, True),
        ("Маржинальность", s.get("margin"), "0.0%", True),
        ("Средний чек", s["avg_check"], MONEY),
        ("Отменённых заказов", s["cancelled_orders"], None),
        ("Возвраты за период, шт (справочно)", s["returned_units"], None),
        ("Возвраты за период, сумма (справочно)", s["returns_amount"], MONEY),
        ("Ещё не выдано покупателям, шт", s["not_issued_units"], None),
        ("«К выводу» по данным Uzum (для сверки)", s.get("to_withdraw"), MONEY),
    ]
    for ln in lines:
        if len(ln) > 3 and ln[3] and not owner:
            continue
        ws.append([ln[0], ln[1]])
        if ln[2]:
            ws.cell(row=ws.max_row, column=2).number_format = ln[2]
    if owner and s.get("missing_cost_units"):
        ws.append([])
        ws.append([f"⚠ У {s['missing_cost_units']} шт нет себестоимости — прибыль завышена"])
    ws.column_dimensions["A"].width = 48
    ws.column_dimensions["B"].width = 26

    _sheet(wb, "По дням", [
        ("Дата", lambda r: date.fromisoformat(r["date"]), "DD.MM.YYYY"), ("Заказов", "orders"),
        ("Продано, шт", "units"), ("Выручка", "revenue", MONEY),
        ("Валовая прибыль", "gross_profit", MONEY, True), ("Чистая прибыль", "net_profit", MONEY, True),
    ], data["series"], owner)

    _sheet(wb, "Товары", [
        ("Товар", "title"), ("Вариант", "sku_title"), ("Магазин", lambda r: shops.get(r["shop_id"], "")),
        ("Продано, шт", "units"), ("Выручка", "revenue", MONEY), ("Комиссия", "commission", MONEY),
        ("Логистика", "logistics", MONEY), ("Себестоимость", "cogs", MONEY, True),
        ("Прибыль", "profit", MONEY, True), ("Маржа", "margin", "0.0%", True),
        ("Возвраты, шт", "returned_units"),
        ("Нет себестоимости, шт", "missing_cost_units", None, True),
    ], data["products"], owner)

    _sheet(wb, "Расходы", [("Статья", "label"), ("Сумма", "amount", MONEY)], data["expenses"], owner)

    stock = await stock_table(session, user.org_id, shop_id)
    _sheet(wb, "Остатки", [
        ("Товар", "title"), ("Вариант", "sku_title"), ("Магазин", "shop_name"), ("Артикул", "article"),
        ("Штрихкод", "barcode"), ("FBO", "qty_fbo"), ("FBS", "qty_fbs"), ("Всего", "stock"),
        ("Продаж в день", "velocity", "0.00"), ("Хватит на, дней", "days_left"),
        ("Статус", lambda r: STATES.get(r["state"], r["state"])), ("Дозаказать, шт", "reorder_qty"),
        ("Цена", "price", MONEY), ("Себестоимость шт", "unit_cost", MONEY, True),
    ], stock, owner)

    pr = await problems(user, session, shop_id, max(30, (d_to - d_from).days + 1))
    _sheet(wb, "Зависшие FBS", [
        ("Заказ", "order_id"), ("Магазин", "shop"), ("Схема", "scheme"), ("Статус", "status"),
        ("Проблема", "reason"), ("Создан", "date_created", "DD.MM.YYYY HH:MM"),
        ("Принять до", "accept_until", "DD.MM.YYYY HH:MM"), ("Сумма", "price", MONEY),
    ], pr["stuck"], owner)
    _sheet(wb, "Отмены", [
        ("Заказ", "order_id"), ("Магазин", "shop"), ("Товар", "title"), ("Вариант", "sku_title"),
        ("Отменено, шт", "qty_cancelled"), ("Сумма", "amount", MONEY),
        ("Дата заказа", "sale_at", "DD.MM.YYYY HH:MM"), ("Причина", "reason"),
    ], pr["cancelled"], owner)
    _sheet(wb, "Возвраты", [
        ("Заказ", "order_id"), ("Магазин", "shop"), ("Товар", "title"), ("Вариант", "sku_title"),
        ("Шт", "qty"), ("Сумма", "amount", MONEY), ("Дата возврата", "return_at", "DD.MM.YYYY HH:MM"),
        ("Дата заказа", "sale_at", "DD.MM.YYYY HH:MM"), ("Причина", "cause"),
    ], pr["returns"], owner)
    _sheet(wb, "Не выдано", [
        ("Заказ", "order_id"), ("Магазин", "shop"), ("Товар", "title"), ("Вариант", "sku_title"),
        ("Шт", "qty"), ("Сумма", "amount", MONEY), ("Дата заказа", "sale_at", "DD.MM.YYYY HH:MM"),
        ("Дней прошло", "days"),
    ], pr["not_issued"], owner)

    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    name = f"MyUzum {shop_name} {d_from:%d.%m.%Y}-{d_to:%d.%m.%Y}.xlsx"
    return StreamingResponse(
        buf, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=\"MyUzum.xlsx\"; filename*=UTF-8''{quote(name)}"})
