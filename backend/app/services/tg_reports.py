"""Тексты отчётов для Telegram: за период (/today, /week, /month, ежедневный в 21:00) и по остаткам (/stock)."""
from __future__ import annotations

import html
from datetime import date, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.services.reports import compute
from app.services.stock import stock_table


def today_local() -> date:
    return datetime.now(get_settings().tz).date()


def money(v: int | float | None) -> str:
    return f"{round(v or 0):,}".replace(",", " ") + " сум"


def num(v: int | float | None) -> str:
    return f"{round(v or 0):,}".replace(",", " ")


def delta(cur: float, prev: float) -> str:
    if not prev:
        return ""
    d = (cur - prev) / abs(prev)
    if abs(d) < 0.005:
        return " (=)"
    return f" ({'▲' if d > 0 else '▼'} {abs(d) * 100:.0f}%)"


def ddmm(d: date) -> str:
    return d.strftime("%d.%m")


async def period_report(session: AsyncSession, org_id: int, d_from: date, d_to: date, title: str,
                        compare_label: str) -> str:
    data = await compute(session, org_id, None, d_from, d_to, "day")
    s = data["summary"]
    length = (d_to - d_from).days + 1
    prev = (await compute(session, org_id, None, d_from - timedelta(days=length), d_from - timedelta(days=1),
                          with_details=False))["summary"]

    lines = [f"<b>{html.escape(title)}</b>"]
    if not s["orders"] and not s["units"]:
        lines.append("Продаж нет.")
    else:
        margin = f", маржа {s['margin'] * 100:.0f}%" if s.get("margin") is not None else ""
        lines += [
            f"🧾 Заказов: <b>{num(s['orders'])}</b>{delta(s['orders'], prev['orders'])}",
            f"📦 Продано: {num(s['units'])} шт",
            f"💰 Выручка: <b>{money(s['net_revenue'])}</b>{delta(s['net_revenue'], prev['net_revenue'])}",
            f"📈 Чистая прибыль: <b>{money(s['net_profit'])}</b>{delta(s['net_profit'], prev['net_profit'])}{margin}",
        ]
        if s["returned_units"]:
            lines.append(f"↩️ Возвраты: {num(s['returned_units'])} шт на {money(s['returns_amount'])}")
        if s["not_issued_units"]:
            lines.append(f"🚚 Ещё не выдано: {num(s['not_issued_units'])} шт")
        if prev["orders"] or prev["net_revenue"]:
            lines.append(f"<i>{compare_label}</i>")

        shops = [b for b in data.get("by_shop", []) if b["orders"] or b["units"]]
        if len(shops) > 1:
            lines.append("")
            for b in shops:
                name = html.escape(b["name"])
                lines.append(f"🏪 {name}: {money(b['net_revenue'])}, прибыль {money(b['net_profit'])}")

        top = sorted([p for p in data.get("products", []) if p["units"] > 0], key=lambda p: -p["net_revenue"])[:3]
        if top:
            lines += ["", "<b>ТОП товаров</b>"]
            for i, p in enumerate(top, 1):
                name = html.escape((p["title"] or p["sku_title"] or "—")[:45])
                lines.append(f"{i}. {name} — {num(p['units'])} шт, {money(p['net_revenue'])}")
        if s.get("missing_cost_units"):
            lines.append(f"\n⚠️ У {num(s['missing_cost_units'])} шт нет себестоимости — прибыль завышена. "
                         "Добавьте партии на сайте.")
    return "\n".join(lines)


async def stock_report(session: AsyncSession, org_id: int, limit: int = 10, header: bool = True) -> str:
    rows = [r for r in await stock_table(session, org_id, None)
            if r["state"] in ("reorder", "out") and r["velocity"] > 0]
    lines = ["<b>📦 Пора заказывать из Китая</b>"] if header else []
    if not rows:
        lines.append("Все ходовые товары в наличии с запасом ✅")
        return "\n".join(lines)
    for r in rows[:limit]:
        name = html.escape(f"{r['title'] or ''} {r['sku_title'] or ''}".strip()[:50])
        left = "нет в наличии" if r["stock"] <= 0 else f"{num(r['stock'])} шт, на {r['days_left']} дн."
        lines.append(f"• {name} ({html.escape(r['shop_name'])}) — {left}; дозаказать ≈{num(r['reorder_qty'])} шт")
    if len(rows) > limit:
        lines.append(f"…и ещё {len(rows) - limit}. Полный список — на сайте в «Остатках».")
    return "\n".join(lines)


async def report_for(session: AsyncSession, org_id: int, kind: str) -> str:
    t = today_local()
    if kind == "today":
        return await period_report(session, org_id, t, t, f"Сегодня, {ddmm(t)}", "в скобках — сравнение со вчера")
    if kind == "week":
        f = t - timedelta(days=6)
        return await period_report(session, org_id, f, t, f"7 дней: {ddmm(f)}–{ddmm(t)}",
                                   "в скобках — сравнение с предыдущими 7 днями")
    if kind == "month":
        f = t.replace(day=1)
        return await period_report(session, org_id, f, t, f"С начала месяца: {ddmm(f)}–{ddmm(t)}",
                                   "в скобках — сравнение с таким же числом дней до этого")
    if kind == "stock":
        return await stock_report(session, org_id)
    raise ValueError(kind)


async def daily_report(session: AsyncSession, org_id: int) -> str:
    t = today_local()
    head = await period_report(session, org_id, t, t, f"📊 Итоги дня, {t.strftime('%d.%m.%Y')}",
                               "в скобках — сравнение со вчера")
    stock = await stock_report(session, org_id, limit=5)
    return f"{head}\n\n{stock}\n\nКоманды: /today /week /month /stock"
