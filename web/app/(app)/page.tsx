"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Bar, BarChart, CartesianGrid, ComposedChart, Legend, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { useApp } from "@/components/AppShell";
import { PeriodFilter, ShopSelect } from "@/components/Filters";
import { Badge, Empty, ErrorBox, Notice, PageTitle, Spinner } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { compact, d, delta, money, num, pct } from "@/lib/format";

const C_REVENUE = "#257de0";
const C_PROFIT = "#f47230";

type Summary = {
  revenue: number; returns_amount: number; net_revenue: number; commission: number; logistics: number;
  cogs?: number; returns_cogs?: number; to_withdraw?: number; expenses_uzum: number; expenses_manual: number; gross_profit?: number;
  net_profit?: number; margin?: number | null; orders: number; cancelled_orders: number; units: number;
  returned_units: number; avg_check: number; missing_cost_units?: number; estimated_cost_units?: number;
  not_issued_units: number; not_issued_amount: number;
};
type Point = { date: string; net_revenue: number; net_profit?: number; orders: number; units: number };
type ProductRow = {
  sku_id: number | null; title: string; sku_title: string; image_url: string | null; units: number;
  net_revenue: number; returned_units: number; profit?: number; margin?: number | null; missing_cost_units?: number;
};
type Dashboard = {
  summary: Summary; previous: Summary; previous_period: { from: string; to: string };
  series: Point[]; products: ProductRow[];
  by_shop: ({ shop_id: number; name: string } & Summary)[];
  expenses: { key: string; label: string; amount: number }[];
};

function Delta({ cur, prev, invert }: { cur: number; prev: number; invert?: boolean }) {
  const v = delta(cur, prev);
  if (v === null) return <span className="text-xs text-slate-400">нет данных для сравнения</span>;
  const good = invert ? v < 0 : v > 0;
  return (
    <span className={`text-xs font-medium ${v === 0 ? "text-slate-500" : good ? "text-emerald-600" : "text-red-600"}`}>
      {v > 0 ? "▲" : v < 0 ? "▼" : "■"} {pct(Math.abs(v), 0)} <span className="font-normal text-slate-400">к прошлому периоду</span>
    </span>
  );
}

function Kpi({ title, value, sub, children }: { title: string; value: string; sub?: React.ReactNode; children?: React.ReactNode }) {
  return (
    <div className="card">
      <div className="text-xs font-medium uppercase tracking-wide text-slate-500">{title}</div>
      <div className="mt-1 text-xl font-semibold tabular-nums sm:text-2xl">{value}</div>
      {sub && <div className="mt-0.5 text-xs text-slate-500">{sub}</div>}
      <div className="mt-1">{children}</div>
    </div>
  );
}

function PnlRow({ label, value, strong, minus }: { label: string; value: number | undefined; strong?: boolean; minus?: boolean }) {
  if (value === undefined) return null;
  return (
    <div className={`flex justify-between gap-4 py-1.5 text-sm ${strong ? "border-t border-slate-200 font-semibold" : "text-slate-600"}`}>
      <span>{label}</span>
      <span className="tabular-nums">{minus && value ? "−" : ""}{money(Math.abs(value))}</span>
    </div>
  );
}

function ProductTable({ rows, isOwner, empty }: { rows: ProductRow[]; isOwner: boolean; empty: string }) {
  if (!rows.length) return <Empty>{empty}</Empty>;
  return (
    <div className="overflow-x-auto">
      <table className="tbl">
        <thead>
          <tr><th>Товар</th><th className="num">Шт.</th><th className="num">Выручка</th>{isOwner && <th className="num">Прибыль</th>}{isOwner && <th className="num">Маржа</th>}</tr>
        </thead>
        <tbody>
          {rows.map((p, i) => (
            <tr key={i}>
              <td>
                <div className="flex items-center gap-2">
                  {p.image_url ? <img src={p.image_url} alt="" className="h-8 w-8 rounded object-cover" /> : <div className="h-8 w-8 rounded bg-slate-100" />}
                  <div className="min-w-[11rem]">
                    <div className="line-clamp-2">{p.title || "—"}</div>
                    <div className="text-xs text-slate-500">{p.sku_title}{p.returned_units ? ` · возвратов ${p.returned_units}` : ""}</div>
                  </div>
                </div>
              </td>
              <td className="num">{num(p.units)}</td>
              <td className="num">{money(p.net_revenue, false)}</td>
              {isOwner && (
                <td className={`num ${(p.profit ?? 0) < 0 ? "text-red-600" : ""}`}>
                  {money(p.profit, false)}
                  {p.missing_cost_units ? <div><Badge tone="amber">нет себестоимости</Badge></div> : null}
                </td>
              )}
              {isOwner && <td className="num">{pct(p.margin)}</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function DashboardPage() {
  const { filter, isOwner, shops } = useApp();
  const [granularity, setGranularity] = useState<"day" | "week" | "month">("day");
  const [data, setData] = useState<Dashboard | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    setError(null);
    api<Dashboard>(`/dashboard${qs({ shop_id: filter.shopId, date_from: filter.from, date_to: filter.to, granularity })}`)
      .then(setData).catch((e) => setError(e.message)).finally(() => setLoading(false));
  }, [filter.shopId, filter.from, filter.to, granularity]);

  const s = data?.summary;
  const p = data?.previous;
  const top = data ? data.products.filter((x) => x.units > 0).slice(0, 10) : [];
  const antiTop = data ? [...data.products].filter((x) => x.units > 0).sort((a, b) => (a.profit ?? a.net_revenue) - (b.profit ?? b.net_revenue)).slice(0, 10) : [];

  return (
    <div className="space-y-4">
      <PageTitle title="Дашборд">
        <ShopSelect />
        <PeriodFilter />
        <a className="btn-ghost whitespace-nowrap" href={`/api/export.xlsx${qs({ shop_id: filter.shopId, date_from: filter.from, date_to: filter.to })}`}>
          ⬇ Excel
        </a>
      </PageTitle>

      {shops.length === 0 && (
        <Notice tone="info">Магазины ещё не подключены. <Link className="underline" href="/settings">Добавьте API-ключ Uzum</Link> — данные загрузятся автоматически.</Notice>
      )}
      <ErrorBox error={error} />
      {loading && !data && <Spinner />}

      {s && p && data && (
        <>
          {isOwner && (s.missing_cost_units ?? 0) > 0 && (
            <Notice>У {num(s.missing_cost_units)} шт. проданных товаров нет себестоимости, поэтому прибыль завышена. <Link className="underline" href="/batches">Добавьте партии</Link>.</Notice>
          )}
          {isOwner && (s.estimated_cost_units ?? 0) > 0 && (
            <Notice tone="info">Для {num(s.estimated_cost_units)} шт. себестоимость оценочная: партий нет или они закончились, поэтому взята цена последней партии или себестоимость из карточки товара в Uzum.</Notice>
          )}

          <div className={`grid grid-cols-2 gap-3 lg:grid-cols-4 ${loading ? "opacity-60" : ""}`}>
            <Kpi title="Выручка" value={money(s.net_revenue)} sub={s.returns_amount ? `без возвратов на ${money(s.returns_amount)}` : undefined}>
              <Delta cur={s.net_revenue} prev={p.net_revenue} />
            </Kpi>
            {isOwner ? (
              <Kpi title="Чистая прибыль" value={money(s.net_profit)} sub={`Маржинальность ${pct(s.margin)}`}>
                <Delta cur={s.net_profit ?? 0} prev={p.net_profit ?? 0} />
              </Kpi>
            ) : (
              <Kpi title="Продано, шт." value={num(s.units)}><Delta cur={s.units} prev={p.units} /></Kpi>
            )}
            <Kpi title="Заказы" value={num(s.orders)} sub={`Отменено: ${num(s.cancelled_orders)}`}>
              <Delta cur={s.orders} prev={p.orders} />
            </Kpi>
            <Kpi title="Средний чек" value={money(s.avg_check)}><Delta cur={s.avg_check} prev={p.avg_check} /></Kpi>
            {isOwner && <Kpi title="Продано, шт." value={num(s.units)}><Delta cur={s.units} prev={p.units} /></Kpi>}
            <Kpi title="Возвраты" value={`${num(s.returned_units)} шт.`} sub={money(s.returns_amount)}>
              <Delta cur={s.returned_units} prev={p.returned_units} invert />
            </Kpi>
            <Kpi title="Ещё не выдано" value={`${num(s.not_issued_units)} шт.`} sub={`на ${money(s.not_issued_amount)} — в пути к покупателям`} />
            <Kpi title="Комиссия + логистика" value={money(s.commission + s.logistics)} sub={s.net_revenue ? `${pct((s.commission + s.logistics) / s.net_revenue)} от выручки` : undefined} />
          </div>

          <div className="grid gap-4 lg:grid-cols-3">
            <div className="card lg:col-span-2">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <h2 className="font-semibold">{isOwner ? "Выручка и чистая прибыль" : "Выручка"}</h2>
                <div className="flex rounded-lg border border-slate-200 p-0.5 text-xs">
                  {(["day", "week", "month"] as const).map((g) => (
                    <button key={g} onClick={() => setGranularity(g)}
                      className={`rounded-md px-2 py-1 ${granularity === g ? "bg-brand-600 text-white" : "text-slate-600"}`}>
                      {{ day: "Дни", week: "Недели", month: "Месяцы" }[g]}
                    </button>
                  ))}
                </div>
              </div>
              <div className="h-72">
                <ResponsiveContainer width="100%" height="100%">
                  <ComposedChart data={data.series} margin={{ top: 4, right: 4, left: 0, bottom: 0 }}>
                    <CartesianGrid stroke="#eef0f3" vertical={false} />
                    <XAxis dataKey="date" tickFormatter={(v) => d(v).slice(0, 5)} tick={{ fontSize: 11, fill: "#64748b" }} tickLine={false} axisLine={{ stroke: "#cbd5e1" }} minTickGap={16} />
                    <YAxis tickFormatter={compact} tick={{ fontSize: 11, fill: "#64748b" }} tickLine={false} axisLine={false} width={56} />
                    <Tooltip formatter={(v: number, name: string) => [money(v), name]} labelFormatter={(v) => d(String(v))} cursor={{ fill: "rgba(100,116,139,0.08)" }} />
                    <Legend wrapperStyle={{ fontSize: 12 }} />
                    <Bar dataKey="net_revenue" name="Выручка" fill={C_REVENUE} radius={[4, 4, 0, 0]} maxBarSize={28} />
                    {isOwner && <Line dataKey="net_profit" name="Чистая прибыль" stroke={C_PROFIT} strokeWidth={2} dot={false} activeDot={{ r: 4, strokeWidth: 2, stroke: "#fff" }} />}
                  </ComposedChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="card">
              <h2 className="mb-2 font-semibold">{isOwner ? "Из чего складывается прибыль" : "Расходы"}</h2>
              <PnlRow label="Выручка (Uzum уже вычел возвраты и отмены)" value={s.revenue} />
              <PnlRow label="Комиссия Uzum" value={s.commission} minus />
              <PnlRow label="Логистика" value={s.logistics} minus />
              {isOwner && s.cogs !== undefined && <PnlRow label="Себестоимость" value={s.cogs ?? 0} minus />}
              {isOwner && <PnlRow label="Валовая прибыль" value={s.gross_profit} strong />}
              {data.expenses.map((e) => <PnlRow key={e.key} label={e.label} value={e.amount} minus />)}
              {isOwner && <PnlRow label="Чистая прибыль" value={s.net_profit} strong />}
              {s.to_withdraw !== undefined && (
                <p className="mt-3 border-t pt-2 text-xs text-slate-500">
                  Для сверки: «К выводу» по этим заказам в Uzum — {money(s.to_withdraw)} (выручка − комиссия − логистика).
                  Возвраты за период: {num(s.returned_units)} шт. на {money(s.returns_amount)} — справочно, в выручке уже учтены.
                </p>
              )}
            </div>
          </div>

          <div className="card">
            <h2 className="mb-3 font-semibold">Заказы</h2>
            <div className="h-48">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={data.series} margin={{ top: 4, right: 4, left: 0, bottom: 0 }}>
                  <CartesianGrid stroke="#eef0f3" vertical={false} />
                  <XAxis dataKey="date" tickFormatter={(v) => d(v).slice(0, 5)} tick={{ fontSize: 11, fill: "#64748b" }} tickLine={false} axisLine={{ stroke: "#cbd5e1" }} minTickGap={16} />
                  <YAxis allowDecimals={false} tick={{ fontSize: 11, fill: "#64748b" }} tickLine={false} axisLine={false} width={40} />
                  <Tooltip formatter={(v: number) => [num(v), "Заказы"]} labelFormatter={(v) => d(String(v))} cursor={{ fill: "rgba(100,116,139,0.08)" }} />
                  <Bar dataKey="orders" name="Заказы" fill={C_REVENUE} radius={[4, 4, 0, 0]} maxBarSize={28} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          {data.by_shop.length > 1 && (
            <div className="card overflow-x-auto">
              <h2 className="mb-2 font-semibold">По магазинам</h2>
              <table className="tbl">
                <thead><tr><th>Магазин</th><th className="num">Выручка</th><th className="num">Заказы</th><th className="num">Шт.</th>{isOwner && <th className="num">Прибыль</th>}{isOwner && <th className="num">Маржа</th>}</tr></thead>
                <tbody>
                  {data.by_shop.map((b) => (
                    <tr key={b.shop_id}>
                      <td className="font-medium">{b.name}</td>
                      <td className="num">{money(b.net_revenue, false)}</td>
                      <td className="num">{num(b.orders)}</td>
                      <td className="num">{num(b.units)}</td>
                      {isOwner && <td className="num">{money(b.net_profit, false)}</td>}
                      {isOwner && <td className="num">{pct(b.margin)}</td>}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          <div className="grid gap-4 xl:grid-cols-2">
            <div className="card">
              <h2 className="mb-2 font-semibold">ТОП-10 товаров {isOwner ? "по прибыли" : "по выручке"}</h2>
              <ProductTable rows={isOwner ? top : [...top].sort((a, b) => b.net_revenue - a.net_revenue)} isOwner={isOwner} empty="Нет продаж за период" />
            </div>
            <div className="card">
              <h2 className="mb-2 font-semibold">Анти-ТОП {isOwner ? "(наименее прибыльные)" : "(меньше всего выручки)"}</h2>
              <ProductTable rows={antiTop} isOwner={isOwner} empty="Нет продаж за период" />
            </div>
          </div>
          <p className="text-xs text-slate-400">
            Продажи — по дате заказа, возвраты — по дате возврата. Сравнение с периодом {d(data.previous_period.from)} — {d(data.previous_period.to)}.
          </p>
        </>
      )}
    </div>
  );
}
