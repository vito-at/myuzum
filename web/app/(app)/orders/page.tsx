"use client";
import { useEffect, useState } from "react";
import { useApp } from "@/components/AppShell";
import { ShopSelect } from "@/components/Filters";
import { Badge, Empty, ErrorBox, PageTitle, Spinner } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { d, dt, money, num } from "@/lib/format";

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type Row = Record<string, any>;
type Data = { stuck: Row[]; cancelled: Row[]; returns: Row[]; not_issued: Row[] };

const STATUS: Record<string, string> = {
  CREATED: "Новый", PACKING: "Сборка", PENDING_DELIVERY: "Ждёт отгрузки", DELIVERING: "Доставляется",
  ACCEPTED_AT_DP: "Принят в ПВЗ", DELIVERED_TO_CUSTOMER_DELIVERY_POINT: "В пункте выдачи", DELIVERED: "Доставлен",
  COMPLETED: "Выполнен", CANCELED: "Отменён", PENDING_CANCELLATION: "Ожидает отмены", RETURNED: "Возвращён",
};

const TABS = [
  { key: "stuck", label: "Зависшие" },
  { key: "not_issued", label: "Не выданы" },
  { key: "cancelled", label: "Отмены" },
  { key: "returns", label: "Возвраты" },
] as const;

function Title({ r }: { r: Row }) {
  return <div><div className="line-clamp-1 max-w-[18rem]">{r.title || "—"}</div><div className="text-xs text-slate-500">{r.sku_title || ""} · {r.shop}</div></div>;
}

export default function OrdersPage() {
  const { filter } = useApp();
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<(typeof TABS)[number]["key"]>("stuck");

  useEffect(() => {
    setData(null);
    api<Data>(`/orders/problems${qs({ shop_id: filter.shopId })}`).then(setData).catch((e) => setError(e.message));
  }, [filter.shopId]);

  const rows = data ? data[tab] : [];
  return (
    <div className="space-y-4">
      <PageTitle title="Проблемные заказы"><ShopSelect /></PageTitle>
      <ErrorBox error={error} />
      <div className="flex flex-wrap gap-2">
        {TABS.map((t) => (
          <button key={t.key} onClick={() => setTab(t.key)} className={tab === t.key ? "btn-primary" : "btn-ghost"}>
            {t.label} {data && <span className="ml-1 rounded-full bg-white/20 px-1.5 text-xs">{data[t.key].length}</span>}
          </button>
        ))}
      </div>
      <div className="card overflow-x-auto p-0">
        {!data ? <Spinner /> : !rows.length ? <Empty>Здесь пусто — отлично!</Empty> : (
          <table className="tbl">
            {tab === "stuck" && (<>
              <thead><tr><th>Заказ</th><th>Магазин</th><th>Схема</th><th>Статус</th><th>Проблема</th><th>Создан</th><th>Срок</th><th className="num">Сумма</th></tr></thead>
              <tbody>{rows.map((r, i) => (
                <tr key={i}><td className="font-medium">{r.order_id}</td><td>{r.shop}</td><td>{r.scheme}</td><td><Badge>{STATUS[r.status] ?? r.status}</Badge></td>
                  <td><Badge tone="red">{r.reason}</Badge></td><td>{dt(r.date_created)}</td><td>{dt(r.deliver_until || r.accept_until)}</td><td className="num">{money(r.price, false)}</td></tr>
              ))}</tbody>
            </>)}
            {tab === "not_issued" && (<>
              <thead><tr><th>Заказ</th><th>Товар</th><th>Дата заказа</th><th className="num">Дней</th><th className="num">Шт.</th><th className="num">Сумма</th></tr></thead>
              <tbody>{rows.map((r, i) => (
                <tr key={i}><td className="font-medium">{r.order_id}</td><td><Title r={r} /></td><td>{dt(r.sale_at)}</td>
                  <td className="num">{r.days >= 10 ? <Badge tone="amber">{r.days}</Badge> : r.days}</td><td className="num">{num(r.qty)}</td><td className="num">{money(r.amount, false)}</td></tr>
              ))}</tbody>
            </>)}
            {tab === "cancelled" && (<>
              <thead><tr><th>Заказ</th><th>Товар</th><th>Статус</th><th>Причина отмены</th><th>Дата заказа</th><th className="num">Отменено шт.</th><th className="num">Сумма</th></tr></thead>
              <tbody>{rows.map((r, i) => (
                <tr key={i}><td className="font-medium">{r.order_id}{r.scheme && <div className="text-xs text-slate-400">{r.scheme}</div>}</td><td><Title r={r} /></td>
                  <td><Badge tone={r.status === "CANCELED" ? "red" : "amber"}>{r.status === "CANCELED" ? "Отменён" : "Частично отменён"}</Badge></td>
                  <td className="max-w-[16rem] text-sm">{r.reason ? r.reason : <span className="text-xs text-slate-400" title="Uzum отдаёт причину отмены через API только для заказов FBS/DBS">нет в API — смотрите в кабинете Uzum</span>}
                    {r.cancelled_at && <div className="text-xs text-slate-400">отменён {dt(r.cancelled_at)}</div>}</td>
                  <td>{dt(r.sale_at)}</td><td className="num">{num(r.qty_cancelled)}</td><td className="num">{money(r.amount, false)}</td></tr>
              ))}</tbody>
            </>)}
            {tab === "returns" && (<>
              <thead><tr><th>Заказ</th><th>Товар</th><th>Дата возврата</th><th>Дата заказа</th><th className="num">Шт.</th><th className="num">Сумма</th><th>Причина</th></tr></thead>
              <tbody>{rows.map((r, i) => (
                <tr key={i}><td className="font-medium">{r.order_id}</td><td><Title r={r} /></td>
                  <td>{d(r.return_at)} {r.date_source === "exact" ? null : <span title={r.date_source === "initial" ? "Возврат уже был при первой загрузке — точная дата неизвестна" : "Дата, когда система обнаружила возврат"} className="text-xs text-slate-400">({r.date_source === "initial" ? "≈" : "обнаружен"})</span>}</td>
                  <td>{d(r.sale_at)}</td><td className="num">{num(r.qty)}</td><td className="num">{money(r.amount, false)}</td><td className="text-xs">{r.cause || "—"}</td></tr>
              ))}</tbody>
            </>)}
          </table>
        )}
      </div>
      <p className="text-xs text-slate-400">Отмены и возвраты — за последние 30 дней. Зависшие — заказы FBS/DBS с просроченным сроком или без движения больше 3 дней.</p>
    </div>
  );
}
