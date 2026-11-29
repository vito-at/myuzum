"use client";
import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { useApp } from "@/components/AppShell";
import { ShopSelect } from "@/components/Filters";
import { Badge, Empty, ErrorBox, Modal, Notice, PageTitle, Spinner } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { addDays, dt, num, todayTashkent, TZ } from "@/lib/format";

type Hunt = {
  id: number; invoice_id: number; date_from: string; date_to: string; time_from: string | null; time_to: string | null;
  status: "active" | "paused" | "done" | "failed" | "cancelled"; status_reason: string | null; checks: number;
  last_checked_at: string | null; last_error: string | null; booked_from: string | null; created_at: string;
  invoice_number?: number | null; stock_title?: string | null; slot_from?: string | null;
};
type Invoice = {
  id: number; shop: string; uzum_invoice_id: number; invoice_number: number | null; status: string | null; status_text: string | null;
  stock_title: string | null; slot_from: string | null; slot_to: string | null; slot_status: string | null;
  remaining_updates: number | null; total_to_stock: number | null; total_accepted: number | null; hunt: Hunt | null;
};
type Event = { id: number; kind: string; message: string; created_at: string };

const HUNT: Record<Hunt["status"], { label: string; tone: "blue" | "amber" | "green" | "red" | "slate" }> = {
  active: { label: "Ловим слот", tone: "blue" },
  paused: { label: "Пауза", tone: "amber" },
  done: { label: "Готово", tone: "green" },
  failed: { label: "Не удалось", tone: "red" },
  cancelled: { label: "Отменено", tone: "slate" },
};

function slotText(from: string | null, to: string | null) {
  if (!from) return "не забронирован";
  const f = new Date(from);
  const day = f.toLocaleDateString("ru-RU", { timeZone: TZ, weekday: "short", day: "2-digit", month: "2-digit" });
  const tf = f.toLocaleTimeString("ru-RU", { timeZone: TZ, hour: "2-digit", minute: "2-digit" });
  const tt = to ? new Date(to).toLocaleTimeString("ru-RU", { timeZone: TZ, hour: "2-digit", minute: "2-digit" }) : "";
  return `${day}, ${tf}${tt ? "–" + tt : ""}`;
}

function windowText(h: Hunt) {
  const d = (s: string) => s.slice(8, 10) + "." + s.slice(5, 7);
  let w = h.date_from === h.date_to ? d(h.date_from) : `${d(h.date_from)}–${d(h.date_to)}`;
  if (h.time_from || h.time_to) w += `, ${h.time_from ?? "00:00"}–${h.time_to ?? "24:00"}`;
  return w;
}

export default function SuppliesPage() {
  const { filter, isOwner } = useApp();
  const [invoices, setInvoices] = useState<Invoice[] | null>(null);
  const [hunts, setHunts] = useState<Hunt[]>([]);
  const [configured, setConfigured] = useState<boolean | null>(null);
  const [robotMsg, setRobotMsg] = useState<string>("");
  const [error, setError] = useState<string | null>(null);
  const [target, setTarget] = useState<Invoice | null>(null);
  const [form, setForm] = useState({ date_from: "", date_to: "", time_from: "", time_to: "" });
  const [formError, setFormError] = useState<string | null>(null);
  const [events, setEvents] = useState<{ hunt: Hunt; items: Event[] } | null>(null);
  const [onlyOpen, setOnlyOpen] = useState(true);

  const load = useCallback(async () => {
    try {
      const [inv, h, p] = await Promise.all([
        api<Invoice[]>(`/fbo/invoices${qs({ shop_id: filter.shopId })}`),
        api<Hunt[]>("/slot-hunts"),
        api<{ configured: boolean; message: string }>("/slot-hunts/provider"),
      ]);
      setInvoices(inv); setHunts(h); setConfigured(p.configured); setRobotMsg(p.message);
    } catch (e) { setError((e as Error).message); }
  }, [filter.shopId]);

  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);

  function openHunt(inv: Invoice) {
    const t = todayTashkent();
    setFormError(null);
    setForm({ date_from: t, date_to: addDays(t, 3), time_from: "", time_to: "" });
    setTarget(inv);
  }

  async function createHunt() {
    if (!target) return;
    setFormError(null);
    try {
      await api("/slot-hunts", { method: "POST", json: { invoice_id: target.id, ...form, time_from: form.time_from || null, time_to: form.time_to || null } });
      setTarget(null);
      await load();
    } catch (e) { setFormError((e as Error).message); }
  }

  async function setStatus(h: Hunt, status: string) {
    if (status === "cancelled" && !confirm("Отменить задание?")) return;
    await api(`/slot-hunts/${h.id}`, { method: "PATCH", json: { status } });
    await load();
  }

  async function showEvents(h: Hunt) {
    setEvents({ hunt: h, items: await api<Event[]>(`/slot-hunts/${h.id}/events`) });
  }

  const closed = new Set(["ACCEPTED", "CANCELLED", "CANCELED", "COMPLETED"]);
  const shown = (invoices || []).filter((i) => !onlyOpen || !closed.has((i.status || "").toUpperCase()));

  return (
    <div className="space-y-4">
      <PageTitle title="FBO-поставки и слоты"><ShopSelect /></PageTitle>

      {configured === false && (
        <Notice>
          <b>Робот слотов сейчас не работает:</b> {robotMsg}. Задания сохранены и запустятся, как только робот будет на связи.{" "}
          {isOwner ? <Link className="underline" href="/settings">Установка и ключ — в «Настройках»</Link> : null}
        </Notice>
      )}
      {configured === true && <Notice tone="ok">Робот слотов на связи: проверяет слоты каждые 30 секунд.</Notice>}
      <Notice tone="info">У каждой поставки Uzum разрешает всего несколько изменений даты. Робот переносит поставку <b>один раз</b>, сразу на первый подходящий слот из вашего окна.</Notice>
      <ErrorBox error={error} />

      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={onlyOpen} onChange={(e) => setOnlyOpen(e.target.checked)} /> Только незавершённые поставки</label>

      {!invoices ? <Spinner /> : !shown.length ? <div className="card"><Empty>Поставок нет. Создайте поставку в кабинете Uzum — она появится здесь в течение 15 минут.</Empty></div> : (
        <div className="grid gap-3 lg:grid-cols-2">
          {shown.map((i) => (
            <div key={i.id} className="card space-y-2">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="font-semibold">Поставка №{i.invoice_number ?? i.uzum_invoice_id}</div>
                  <div className="text-xs text-slate-500">{i.shop} · {i.stock_title ?? "склад —"} · {num(i.total_to_stock)} шт.</div>
                </div>
                <Badge>{i.status_text || i.status || "—"}</Badge>
              </div>
              <div className="text-sm">
                Слот: <b>{slotText(i.slot_from, i.slot_to)}</b>
                {i.slot_status === "CANCELED" && <Badge tone="red">отменён</Badge>}
              </div>
              <div className="text-xs text-slate-500">Можно изменить ещё: {i.remaining_updates ?? "?"} раз</div>
              {i.hunt ? (
                <div className="rounded-lg border border-brand-100 bg-brand-50 p-2 text-sm">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div><Badge tone={HUNT[i.hunt.status].tone}>{HUNT[i.hunt.status].label}</Badge> <span className="ml-1">цель: {windowText(i.hunt)}</span></div>
                    <div className="flex gap-2 text-xs">
                      {i.hunt.status === "active" ? <button className="text-brand-700" onClick={() => setStatus(i.hunt!, "paused")}>Пауза</button>
                        : <button className="text-brand-700" onClick={() => setStatus(i.hunt!, "active")}>Возобновить</button>}
                      <button className="text-red-600" onClick={() => setStatus(i.hunt!, "cancelled")}>Отменить</button>
                      <button className="text-slate-600" onClick={() => showEvents(i.hunt!)}>Журнал</button>
                    </div>
                  </div>
                  <div className="mt-1 text-xs text-slate-500">Проверок: {num(i.hunt.checks)} · последняя {dt(i.hunt.last_checked_at)}</div>
                  {i.hunt.last_error && <div className="mt-1 text-xs text-amber-700">{i.hunt.last_error}</div>}
                </div>
              ) : (
                <button className="btn-primary" disabled={i.remaining_updates === 0} onClick={() => openHunt(i)}>
                  🎯 Ловить слот
                </button>
              )}
            </div>
          ))}
        </div>
      )}

      {hunts.some((h) => !["active", "paused"].includes(h.status)) && (
        <div className="card overflow-x-auto">
          <h2 className="mb-2 font-semibold">История заданий</h2>
          <table className="tbl">
            <thead><tr><th>Поставка</th><th>Цель</th><th>Статус</th><th>Результат</th><th /></tr></thead>
            <tbody>
              {hunts.filter((h) => !["active", "paused"].includes(h.status)).map((h) => (
                <tr key={h.id}>
                  <td>№{h.invoice_number ?? "—"}<div className="text-xs text-slate-500">{h.stock_title}</div></td>
                  <td className="whitespace-nowrap">{windowText(h)}</td>
                  <td><Badge tone={HUNT[h.status].tone}>{HUNT[h.status].label}</Badge></td>
                  <td className="text-xs">{h.status_reason}</td>
                  <td><button className="text-xs text-slate-600" onClick={() => showEvents(h)}>Журнал</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <Modal open={!!target} onClose={() => setTarget(null)} title={`Ловить слот — поставка №${target?.invoice_number ?? ""}`}>
        {target && (
          <div className="space-y-3">
            <p className="text-sm text-slate-600">Сейчас: <b>{slotText(target.slot_from, target.slot_to)}</b>. Робот будет проверять свободные слоты каждые ~30 секунд и перенесёт поставку на <b>самый ранний</b> подходящий слот.</p>
            <div className="grid grid-cols-2 gap-3">
              <div><label className="label">Дата с</label><input type="date" className="input" value={form.date_from} min={todayTashkent()} onChange={(e) => setForm({ ...form, date_from: e.target.value })} /></div>
              <div><label className="label">Дата по</label><input type="date" className="input" value={form.date_to} min={form.date_from} onChange={(e) => setForm({ ...form, date_to: e.target.value })} /></div>
              <div><label className="label">Время с (необязательно)</label><input type="time" className="input" value={form.time_from} onChange={(e) => setForm({ ...form, time_from: e.target.value })} /></div>
              <div><label className="label">Время до (необязательно)</label><input type="time" className="input" value={form.time_to} onChange={(e) => setForm({ ...form, time_to: e.target.value })} /></div>
            </div>
            {target.remaining_updates !== null && <Notice tone="info">Uzum разрешает изменить эту поставку ещё {target.remaining_updates} раз — робот потратит одно изменение.</Notice>}
            <ErrorBox error={formError} />
            <div className="flex justify-end gap-2"><button className="btn-ghost" onClick={() => setTarget(null)}>Отмена</button><button className="btn-primary" onClick={createHunt}>Запустить</button></div>
          </div>
        )}
      </Modal>

      <Modal open={!!events} onClose={() => setEvents(null)} title="Журнал задания">
        {events && (events.items.length === 0 ? <Empty>Событий нет</Empty> : (
          <ul className="space-y-2 text-sm">
            {events.items.map((e) => (
              <li key={e.id} className="border-b border-slate-100 pb-2"><div className="text-xs text-slate-400">{dt(e.created_at)}</div>{e.message}</li>
            ))}
          </ul>
        ))}
      </Modal>
    </div>
  );
}
