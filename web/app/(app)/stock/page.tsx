"use client";
import { useEffect, useMemo, useState } from "react";
import { useApp } from "@/components/AppShell";
import { ShopSelect } from "@/components/Filters";
import { Badge, Empty, ErrorBox, PageTitle, Spinner } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { money, num } from "@/lib/format";

type Row = {
  sku_id: number; shop_name: string; title: string; sku_title: string; article: string | null; image_url: string | null;
  price: number | null; qty_fbo: number; qty_fbs: number; stock: number; sold_window: number; velocity: number;
  lead_time_days: number; unit_cost?: number | null; days_left: number | null; state: "out" | "reorder" | "soon" | "ok" | "no_sales";
  reorder_qty: number;
};

const STATE: Record<Row["state"], { label: string; tone: "red" | "amber" | "blue" | "green" | "slate" }> = {
  out: { label: "Нет в наличии", tone: "red" },
  reorder: { label: "Пора заказывать", tone: "red" },
  soon: { label: "Скоро заказывать", tone: "amber" },
  ok: { label: "Хватает", tone: "green" },
  no_sales: { label: "Нет продаж", tone: "slate" },
};

export default function StockPage() {
  const { filter, isOwner } = useApp();
  const [rows, setRows] = useState<Row[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [onlyAlerts, setOnlyAlerts] = useState(false);

  useEffect(() => {
    setRows(null);
    api<Row[]>(`/stock${qs({ shop_id: filter.shopId })}`).then(setRows).catch((e) => setError(e.message));
  }, [filter.shopId]);

  const shown = useMemo(() => (rows || []).filter((r) =>
    (!onlyAlerts || r.state === "out" || r.state === "reorder" || r.state === "soon") &&
    (!q || `${r.title} ${r.sku_title} ${r.article ?? ""}`.toLowerCase().includes(q.toLowerCase()))), [rows, q, onlyAlerts]);
  const alerts = (rows || []).filter((r) => r.state === "reorder" || (r.state === "out" && r.velocity > 0)).length;

  async function setLead(r: Row) {
    const v = prompt(`Срок поставки из Китая для «${r.sku_title}», дней (пусто — по умолчанию):`, String(r.lead_time_days));
    if (v === null) return;
    await api(`/skus/${r.sku_id}`, { method: "PATCH", json: { lead_time_days: v.trim() ? Number(v) : null } });
    setRows(await api<Row[]>(`/stock${qs({ shop_id: filter.shopId })}`));
  }

  return (
    <div className="space-y-4">
      <PageTitle title="Остатки и прогноз">
        <ShopSelect />
      </PageTitle>
      <ErrorBox error={error} />
      <div className="flex flex-wrap items-center gap-3">
        <input className="input max-w-xs" placeholder="Поиск по названию или артикулу" value={q} onChange={(e) => setQ(e.target.value)} />
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={onlyAlerts} onChange={(e) => setOnlyAlerts(e.target.checked)} /> Только требующие внимания</label>
        {alerts > 0 && <Badge tone="red">Пора заказывать: {alerts}</Badge>}
      </div>
      <div className="card overflow-x-auto p-0">
        {!rows ? <Spinner /> : !shown.length ? <Empty>Нет товаров</Empty> : (
          <table className="tbl">
            <thead>
              <tr>
                <th>Товар</th><th className="num">Склад Uzum</th><th className="num">FBS</th><th className="num">Всего</th>
                <th className="num">Продаж/день</th><th className="num">Хватит на</th><th>Статус</th><th className="num">Дозаказать</th>
                {isOwner && <th className="num">Себест.</th>}<th className="num">Цена</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <tr key={r.sku_id}>
                  <td>
                    <div className="flex items-center gap-2">
                      {r.image_url ? <img src={r.image_url} alt="" className="h-9 w-9 rounded object-cover" /> : <div className="h-9 w-9 rounded bg-slate-100" />}
                      <div>
                        <div className="line-clamp-1 max-w-[18rem]">{r.title}</div>
                        <div className="text-xs text-slate-500">{r.sku_title}{r.article ? ` · ${r.article}` : ""} · {r.shop_name}</div>
                      </div>
                    </div>
                  </td>
                  <td className="num">{num(r.qty_fbo)}</td>
                  <td className="num">{num(r.qty_fbs)}</td>
                  <td className="num font-medium">{num(r.stock)}</td>
                  <td className="num">{r.velocity ? r.velocity.toFixed(2) : "—"}</td>
                  <td className="num">{r.days_left !== null ? `${r.days_left} дн.` : "—"}</td>
                  <td>
                    <Badge tone={STATE[r.state].tone}>{STATE[r.state].label}</Badge>
                    <button className="ml-1 text-xs text-slate-400 hover:text-brand-600" title="Срок поставки" onClick={() => setLead(r)}>⏱{r.lead_time_days}д</button>
                  </td>
                  <td className="num">{r.reorder_qty ? num(r.reorder_qty) : "—"}</td>
                  {isOwner && <td className="num">{money(r.unit_cost, false)}</td>}
                  <td className="num">{money(r.price, false)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
      <p className="text-xs text-slate-400">
        Скорость — продажи за последние 30 дней (без отмен и возвратов). «Пора заказывать» — остатка хватит меньше, чем на срок поставки + 7 дней запаса.
        «Дозаказать» — сколько нужно, чтобы покрыть поставку, запас и ещё 30 дней продаж.
      </p>
    </div>
  );
}
