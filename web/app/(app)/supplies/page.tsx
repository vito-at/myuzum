"use client";
import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useApp } from "@/components/AppShell";
import { ShopSelect } from "@/components/Filters";
import { Badge, Empty, ErrorBox, Modal, Notice, PageTitle, Spinner } from "@/components/ui";
import { api, qs } from "@/lib/api";
import { addDays, dt, money, num, todayTashkent, TZ } from "@/lib/format";

type Hunt = {
  id: number; invoice_id: number; date_from: string; date_to: string; time_from: string | null; time_to: string | null;
  status: "active" | "paused" | "done" | "failed" | "cancelled"; status_reason: string | null; checks: number;
  last_checked_at: string | null; last_error: string | null; booked_from: string | null; created_at: string;
  invoice_number?: string | null; stock_title?: string | null; slot_from?: string | null;
  last_seen?: { at: string; count: number; slots: [number, number][] } | null;
};
type Invoice = {
  id: number; shop: string; uzum_invoice_id: number; invoice_number: string; status: string | null; status_text: string | null;
  stock_title: string | null; slot_from: string | null; slot_to: string | null; slot_status: string | null;
  remaining_updates: number | null; total_to_stock: number | null; total_accepted: number | null;
  full_price: number | null; blocked_reason: string | null; hunt: Hunt | null;
};
type Event = { id: number; kind: string; message: string; created_at: string };
type Tone = "blue" | "amber" | "green" | "red" | "slate";

// Статусы поставок — как в кабинете Uzum
const STATUS: Record<string, { label: string; tone: Tone }> = {
  CREATED: { label: "Создана", tone: "slate" },
  ACCEPTANCE_IN_PROGRESS: { label: "Идёт приёмка", tone: "amber" },
  ACCEPTED: { label: "Принята на складе", tone: "green" },
  CANCELED: { label: "Отменена", tone: "red" },
  CANCELLED: { label: "Отменена", tone: "red" },
};
const STATUS_FILTERS = [
  { key: "", label: "Все поставки" },
  { key: "CREATED", label: "Создана" },
  { key: "ACCEPTED", label: "Принята на складе" },
  { key: "CANCELED", label: "Отменена" },
];

const HUNT: Record<Hunt["status"], { label: string; tone: Tone }> = {
  active: { label: "Ловим слот", tone: "blue" },
  paused: { label: "Пауза", tone: "amber" },
  done: { label: "Готово", tone: "green" },
  failed: { label: "Не удалось", tone: "red" },
  cancelled: { label: "Отменено", tone: "slate" },
};

const fmtDate = (iso: string) => new Date(iso).toLocaleDateString("ru-RU", { timeZone: TZ, day: "2-digit", month: "2-digit", year: "numeric" });
const fmtTime = (iso: string) => new Date(iso).toLocaleTimeString("ru-RU", { timeZone: TZ, hour: "2-digit", minute: "2-digit" });

function SlotCell({ inv }: { inv: Invoice }) {
  if (!inv.slot_from) return <span className="text-brand-700">Не выбрано</span>;
  const cancelled = inv.slot_status === "CANCELED";
  return (
    <div className={cancelled ? "text-slate-400 line-through" : ""}>
      <div>{fmtDate(inv.slot_from)}</div>
      {inv.slot_to && <div className="text-xs text-slate-500">{fmtTime(inv.slot_from)} – {fmtTime(inv.slot_to)}</div>}
    </div>
  );
}

function seenText(h: Hunt) {
  const ls = h.last_seen;
  if (!ls) return null;
  if (!ls.count) return "Кабинет сейчас не показывает свободных слотов";
  const [a, b] = ls.slots[0];
  const day = new Date(a).toLocaleDateString("ru-RU", { timeZone: TZ, day: "2-digit", month: "2-digit", year: "numeric" });
  const tf = new Date(a).toLocaleTimeString("ru-RU", { timeZone: TZ, hour: "2-digit", minute: "2-digit" });
  const tt = new Date(b).toLocaleTimeString("ru-RU", { timeZone: TZ, hour: "2-digit", minute: "2-digit" });
  return `Ближайший свободный в кабинете: ${day} ${tf}–${tt}${ls.count > 1 ? ` (+${ls.count - 1})` : ""}`;
}

function windowText(h: Hunt) {
  const d = (s: string) => s.slice(8, 10) + "." + s.slice(5, 7);
  let w = h.date_from === h.date_to ? d(h.date_from) : `${d(h.date_from)}–${d(h.date_to)}`;
  if (h.time_from || h.time_to) w += `, ${h.time_from ?? "00:00"}–${h.time_to ?? "24:00"}`;
  return w;
}

export default function SuppliesPage() {
  const { filter, isOwner, shops } = useApp();
  const [invoices, setInvoices] = useState<Invoice[] | null>(null);
  const [hunts, setHunts] = useState<Hunt[]>([]);
  const [configured, setConfigured] = useState<boolean | null>(null);
  const [robotMsg, setRobotMsg] = useState<string>("");
  const [error, setError] = useState<string | null>(null);
  const [target, setTarget] = useState<Invoice | null>(null);
  const [editing, setEditing] = useState<Hunt | null>(null);
  const [form, setForm] = useState({ date_from: "", date_to: "", time_from: "", time_to: "" });
  const [formError, setFormError] = useState<string | null>(null);
  const [events, setEvents] = useState<{ hunt: Hunt; items: Event[] } | null>(null);
  const [statusFilter, setStatusFilter] = useState("CREATED");
  const [search, setSearch] = useState("");
  const [refreshing, setRefreshing] = useState(false);

  const load = useCallback(async () => {
    try {
      const [inv, h, p] = await Promise.all([
        api<Invoice[]>(`/fbo/invoices${qs({ shop_id: filter.shopId })}`),
        api<Hunt[]>("/slot-hunts"),
        api<{ configured: boolean; message: string }>("/slot-hunts/provider"),
      ]);
      setInvoices(inv); setHunts(h); setConfigured(p.configured); setRobotMsg(p.message); setError(null);
    } catch (e) { setError((e as Error).message); }
  }, [filter.shopId]);

  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);

  async function refreshFromUzum() {
    setRefreshing(true);
    setError(null);
    try { await api("/fbo/invoices/refresh", { method: "POST" }); await load(); }
    catch (e) { setError((e as Error).message); }
    finally { setRefreshing(false); }
  }

  function openEdit(inv: Invoice, h: Hunt) {
    setFormError(null);
    setForm({ date_from: h.date_from, date_to: h.date_to, time_from: h.time_from ?? "", time_to: h.time_to ?? "" });
    setEditing(h);
    setTarget(inv);
  }

  function closeModal() {
    setTarget(null);
    setEditing(null);
  }

  function openHunt(inv: Invoice) {
    setEditing(null);
    const t = todayTashkent();
    setFormError(null);
    setForm({ date_from: t, date_to: addDays(t, 3), time_from: "", time_to: "" });
    setTarget(inv);
  }

  async function createHunt() {
    if (!target) return;
    setFormError(null);
    try {
      const window = { ...form, time_from: form.time_from || null, time_to: form.time_to || null };
      if (editing) await api(`/slot-hunts/${editing.id}`, { method: "PUT", json: window });
      else await api("/slot-hunts", { method: "POST", json: { invoice_id: target.id, ...window } });
      closeModal();
      await load();
    } catch (e) { setFormError((e as Error).message); }
  }

  async function setStatus(h: Hunt, status: string) {
    await api(`/slot-hunts/${h.id}`, { method: "PATCH", json: { status } });
    await load();
  }

  async function showEvents(h: Hunt) {
    setEvents({ hunt: h, items: await api<Event[]>(`/slot-hunts/${h.id}/events`) });
  }

  const shown = useMemo(() => (invoices || []).filter((i) => {
    const st = (i.status || "").toUpperCase();
    if (statusFilter === "CANCELED" ? !["CANCELED", "CANCELLED"].includes(st) : statusFilter && st !== statusFilter) return false;
    const q = search.trim();
    return !q || i.invoice_number.includes(q) || String(i.uzum_invoice_id).includes(q);
  }), [invoices, statusFilter, search]);
  const multiShop = shops.length > 1 && !filter.shopId;
  const history = hunts.filter((h) => !["active", "paused"].includes(h.status));

  return (
    <div className="space-y-4">
      <PageTitle title="Поставки FBO">
        <ShopSelect />
        <button className="btn-ghost" onClick={refreshFromUzum} disabled={refreshing}>{refreshing ? "Обновляем…" : "🔄 Обновить из Uzum"}</button>
      </PageTitle>

      {configured === false && (
        <Notice>
          <b>Робот слотов сейчас не работает:</b> {robotMsg}. Задания сохранены и запустятся, как только робот будет на связи.{" "}
          {isOwner ? <Link className="underline" href="/settings">Установка и ключ — в «Настройках»</Link> : null}
        </Notice>
      )}
      {configured === true && <Notice tone="ok">Робот слотов на связи: проверяет слоты примерно каждые 3 секунды.</Notice>}
      <ErrorBox error={error} />

      <div className="card space-y-3 p-0">
        <div className="flex flex-wrap gap-2 px-4 pt-4">
          <input className="input max-w-xs" placeholder="Номер поставки" value={search} onChange={(e) => setSearch(e.target.value)} />
          <select className="input w-auto" value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)}>
            {STATUS_FILTERS.map((s) => <option key={s.key} value={s.key}>{s.label}</option>)}
          </select>
        </div>
        <div className="overflow-x-auto">
          {!invoices ? <Spinner /> : !shown.length ? (
            <Empty>Поставок нет. Если вы только что создали поставку в кабинете — нажмите «Обновить из Uzum».</Empty>
          ) : (
            <table className="tbl">
              <thead>
                <tr>
                  <th>Статус</th><th>Номер</th><th>Время поставки</th><th>Место приёма</th>
                  <th className="num">Товары, шт<div className="font-normal normal-case tracking-normal text-slate-400">план / факт</div></th>
                  <th className="num">Стоимость, сум</th><th>Робот слотов</th>
                </tr>
              </thead>
              <tbody>
                {shown.map((i) => {
                  const st = STATUS[(i.status || "").toUpperCase()] || { label: i.status_text || i.status || "—", tone: "slate" as Tone };
                  const h = i.hunt;
                  return (
                    <tr key={i.id} className={h?.status === "active" ? "bg-brand-50/60" : ""}>
                      <td><Badge tone={st.tone}>{st.label}</Badge></td>
                      <td className="whitespace-nowrap font-medium">
                        {i.invoice_number}
                        {multiShop && <div className="text-xs font-normal text-slate-500">{i.shop}</div>}
                      </td>
                      <td className="whitespace-nowrap"><SlotCell inv={i} /></td>
                      <td>{i.stock_title || "—"}</td>
                      <td className="num">{num(i.total_to_stock)}{i.total_accepted ? <span className="text-slate-400"> / {num(i.total_accepted)}</span> : null}</td>
                      <td className="num">{money(i.full_price, false)}</td>
                      <td className="min-w-[14rem]">
                        {h ? (
                          <div className="space-y-1">
                            <div className="flex flex-wrap items-center gap-2">
                              <Badge tone={HUNT[h.status].tone}>{HUNT[h.status].label}</Badge>
                              <span className="text-xs">на {windowText(h)}</span>
                            </div>
                            <div className="flex flex-wrap gap-3 text-xs">
                              {h.status === "active"
                                ? <button className="text-brand-700" onClick={() => setStatus(h, "paused")}>Пауза</button>
                                : <button className="text-brand-700" onClick={() => setStatus(h, "active")}>Возобновить</button>}
                              <button className="text-brand-700" onClick={() => openEdit(i, h)}>Изменить</button>
                              <button className="text-red-600" onClick={() => setStatus(h, "cancelled")}>Отменить</button>
                              <button className="text-slate-600" onClick={() => showEvents(h)}>Журнал</button>
                            </div>
                            <div className="text-xs text-slate-500">Проверок: {num(h.checks)} · {dt(h.last_checked_at)}</div>
                            {seenText(h) && <div className="text-xs text-slate-500">{seenText(h)}</div>}
                            {(h.status === "paused" ? h.status_reason : h.last_error) && (
                              <div className="max-w-xs text-xs text-amber-700">{h.status === "paused" ? h.status_reason : h.last_error}</div>
                            )}
                          </div>
                        ) : i.blocked_reason ? (
                          <span className="block max-w-[14rem] text-xs text-slate-400">{i.blocked_reason.split(" — ")[0]}</span>
                        ) : (
                          <div className="space-y-1">
                            <button className="btn-primary px-2 py-1 text-xs" onClick={() => openHunt(i)}>🎯 Ловить слот</button>
                            {i.remaining_updates !== null && <div className="text-xs text-slate-400">изменений осталось: {i.remaining_updates}</div>}
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </div>

      {history.length > 0 && (
        <div className="card overflow-x-auto">
          <h2 className="mb-2 font-semibold">История заданий робота</h2>
          <table className="tbl">
            <thead><tr><th>Поставка</th><th>Цель</th><th>Статус</th><th>Результат</th><th /></tr></thead>
            <tbody>
              {history.map((h) => (
                <tr key={h.id}>
                  <td className="whitespace-nowrap">№{h.invoice_number ?? "—"}<div className="text-xs text-slate-500">{h.stock_title}</div></td>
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

      <Modal open={!!target} onClose={closeModal} title={`${editing ? "Изменить задание" : "Ловить слот"} — поставка №${target?.invoice_number ?? ""}`}>
        {target && (
          <div className="space-y-3">
            <p className="text-sm text-slate-600">
              Сейчас: <b>{target.slot_from ? `${fmtDate(target.slot_from)} ${fmtTime(target.slot_from)}` : "время не выбрано"}</b>.
              Робот проверяет свободные слоты примерно каждые 3 секунды и сразу бронирует <b>самый ранний</b> подходящий.
            </p>
            <div className="grid grid-cols-2 gap-3">
              <div><label className="label">Дата с</label><input type="date" className="input" value={form.date_from} min={todayTashkent()} onChange={(e) => setForm({ ...form, date_from: e.target.value })} /></div>
              <div><label className="label">Дата по</label><input type="date" className="input" value={form.date_to} min={form.date_from} onChange={(e) => setForm({ ...form, date_to: e.target.value })} /></div>
              <div><label className="label">Время с (необязательно)</label><input type="time" className="input" value={form.time_from} onChange={(e) => setForm({ ...form, time_from: e.target.value })} /></div>
              <div><label className="label">Время до (необязательно)</label><input type="time" className="input" value={form.time_to} onChange={(e) => setForm({ ...form, time_to: e.target.value })} /></div>
            </div>
            {editing && <Notice tone="info">Задание продолжит работу с новыми датами — счётчик проверок и журнал сохранятся.</Notice>}
            {!editing && target.remaining_updates !== null && target.slot_from && (
              <Notice tone="info">Uzum разрешает изменить эту поставку ещё {target.remaining_updates} раз — робот потратит одно изменение.</Notice>
            )}
            <ErrorBox error={formError} />
            <div className="flex justify-end gap-2"><button className="btn-ghost" onClick={closeModal}>Отмена</button><button className="btn-primary" onClick={createHunt}>{editing ? "Сохранить" : "Запустить"}</button></div>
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
