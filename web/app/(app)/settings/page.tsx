"use client";
import { useCallback, useEffect, useState } from "react";
import { useApp } from "@/components/AppShell";
import { Badge, Empty, ErrorBox, Notice, PageTitle, Spinner } from "@/components/ui";
import { api } from "@/lib/api";
import { dt, num } from "@/lib/format";

type Key = { id: number; title: string; token_hint: string; status: string; last_ok_at: string | null; last_error: string | null; sync_requested_at: string | null };
type Run = { id: number; entity: string; shop: string | null; status: string; rows: number; error: string | null; started_at: string; finished_at: string | null };
type U = { id: number; login: string; full_name: string; role: string; is_active: boolean };

const ENTITY: Record<string, string> = { shops: "Магазины", products: "Товары", stocks: "Остатки FBS", fbs_orders: "Заказы FBS", finance: "Продажи (финансы)", expenses: "Расходы", fbo_invoices: "FBO-поставки" };

function KeysSection() {
  const { reloadShops, shops } = useApp();
  const [keys, setKeys] = useState<Key[] | null>(null);
  const [form, setForm] = useState({ title: "Uzum", token: "" });
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => api<Key[]>("/api-keys").then(setKeys).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true); setError(null); setMsg(null);
    try {
      const r = await api<{ shops: { name: string }[] }>("/api-keys", { method: "POST", json: form });
      setMsg(`Ключ подключён. Найдены магазины: ${r.shops.map((s) => s.name).join(", ")}. Первая загрузка данных начнётся в течение минуты.`);
      setForm({ title: "Uzum", token: "" });
      await Promise.all([load(), reloadShops()]);
    } catch (err) { setError((err as Error).message); } finally { setBusy(false); }
  }

  async function remove(k: Key) {
    if (!confirm(`Удалить ключ «${k.title}»? Магазины и все их данные будут удалены из системы.`)) return;
    await api(`/api-keys/${k.id}`, { method: "DELETE" });
    await Promise.all([load(), reloadShops()]);
  }

  async function toggleShop(id: number, is_active: boolean) {
    await api(`/shops/${id}`, { method: "PATCH", json: { is_active } });
    await reloadShops();
  }

  return (
    <div className="card space-y-3">
      <h2 className="font-semibold">API-ключ Uzum</h2>
      <p className="text-sm text-slate-500">Кабинет продавца Uzum → «Ключи API» → создать ключ. Достаточно прав только на чтение. Ключ хранится в зашифрованном виде и больше не показывается.</p>
      {!keys ? <Spinner /> : keys.map((k) => (
        <div key={k.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 p-3">
          <div>
            <div className="font-medium">{k.title} <span className="text-xs text-slate-400">ключ {k.token_hint}</span></div>
            <div className="text-xs text-slate-500">Последняя успешная синхронизация: {dt(k.last_ok_at)}{k.sync_requested_at ? " · в очереди на синхронизацию" : ""}</div>
            {k.last_error && <div className="mt-1 text-xs text-red-600">{k.last_error}</div>}
          </div>
          <div className="flex items-center gap-2">
            <Badge tone={k.status === "ok" ? "green" : k.status === "error" ? "red" : "slate"}>{k.status === "ok" ? "Работает" : k.status === "error" ? "Ошибка" : "Новый"}</Badge>
            <button className="btn-danger" onClick={() => remove(k)}>Удалить</button>
          </div>
        </div>
      ))}
      <form onSubmit={add} className="grid gap-2 sm:grid-cols-[1fr_2fr_auto]">
        <input className="input" placeholder="Название" value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} />
        <input className="input" type="password" autoComplete="off" placeholder="Вставьте API-ключ" value={form.token} onChange={(e) => setForm({ ...form, token: e.target.value })} required />
        <button className="btn-primary" disabled={busy}>{busy ? "Проверяем…" : "Подключить"}</button>
      </form>
      <ErrorBox error={error} />
      {msg && <Notice tone="ok">{msg}</Notice>}

      {shops.length > 0 && (
        <div>
          <h3 className="mb-1 mt-2 text-sm font-semibold">Магазины</h3>
          {shops.map((s) => (
            <label key={s.id} className="flex items-center justify-between border-b border-slate-100 py-2 text-sm">
              <span>{s.name} <span className="text-xs text-slate-400">ID {s.uzum_shop_id}</span></span>
              <span className="flex items-center gap-2 text-xs text-slate-500">синхронизировать <input type="checkbox" checked={s.is_active} onChange={(e) => toggleShop(s.id, e.target.checked)} /></span>
            </label>
          ))}
        </div>
      )}
    </div>
  );
}

type Cab = { configured: boolean; status?: string; token_hint?: string; account_name?: string | null; expires_at?: string | null; last_check_at?: string | null; last_error?: string | null };

function CabinetSection() {
  const [cab, setCab] = useState<Cab | null>(null);
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const load = useCallback(() => api<Cab>("/cabinet-session").then(setCab).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);

  async function save(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setError(null); setMsg(null);
    try { setCab(await api<Cab>("/cabinet-session", { method: "PUT", json: { token } })); setToken(""); setMsg("Токен принят. Робот слотов может работать."); }
    catch (err) { setError((err as Error).message); } finally { setBusy(false); }
  }
  async function remove() {
    await api("/cabinet-session", { method: "DELETE" }); setMsg(null); await load();
  }
  const daysLeft = cab?.expires_at ? Math.floor((new Date(cab.expires_at).getTime() - Date.now()) / 86400000) : null;

  return (
    <div className="card space-y-3">
      <h2 className="font-semibold">Доступ робота слотов к кабинету Uzum</h2>
      <p className="text-sm text-slate-500">
        Официальный API не умеет менять слоты FBO-поставок, поэтому робот действует от имени входа в кабинет seller.uzum.uz.
        Лучше входить под отдельным сотрудником с ролью «Менеджер», а не под владельцем. Токен действует около 30 дней, хранится зашифрованным и больше не показывается.
      </p>
      {cab?.status && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 p-3 text-sm">
          <div>
            <div className="font-medium">{cab.account_name || "Аккаунт кабинета"} <span className="text-xs text-slate-400">токен {cab.token_hint ? "…" + cab.token_hint : ""}</span></div>
            <div className="text-xs text-slate-500">
              Действует до {dt(cab.expires_at)}{daysLeft !== null ? ` (осталось ${Math.max(daysLeft, 0)} дн.)` : ""} · проверен {dt(cab.last_check_at)}
            </div>
            {cab.last_error && <div className="mt-1 text-xs text-red-600">{cab.last_error}</div>}
          </div>
          <div className="flex items-center gap-2">
            <Badge tone={cab.status === "ok" ? (daysLeft !== null && daysLeft < 3 ? "amber" : "green") : "red"}>{cab.status === "ok" ? "Работает" : "Истёк — вставьте новый"}</Badge>
            <button className="btn-danger" onClick={remove}>Удалить</button>
          </div>
        </div>
      )}
      <details className="text-sm text-slate-600">
        <summary className="cursor-pointer font-medium text-brand-700">Где взять токен</summary>
        <ol className="mt-2 list-decimal space-y-1 pl-5">
          <li>Откройте seller.uzum.uz в Chrome под сотрудником-роботом.</li>
          <li>Нажмите Ctrl+Shift+I → вкладка Network → фильтр Fetch/XHR, обновите страницу (F5).</li>
          <li>Нажмите на любой запрос к api-seller.uzum.uz (например, «shop/» или «invoice»).</li>
          <li>Справа откройте Headers → Request Headers и найдите строку <b>authorization: Bearer …</b>.</li>
          <li>Скопируйте значение целиком и вставьте ниже. Никуда больше его не отправляйте.</li>
        </ol>
      </details>
      <form onSubmit={save} className="grid gap-2 sm:grid-cols-[1fr_auto]">
        <input className="input" type="password" autoComplete="off" placeholder="Bearer eyJ… или сам токен" value={token} onChange={(e) => setToken(e.target.value)} required />
        <button className="btn-primary" disabled={busy}>{busy ? "Проверяем…" : cab?.status ? "Заменить токен" : "Подключить"}</button>
      </form>
      <ErrorBox error={error} />
      {msg && <Notice tone="ok">{msg}</Notice>}
    </div>
  );
}

function SyncSection() {
  const [runs, setRuns] = useState<Run[] | null>(null);
  const [queued, setQueued] = useState(false);
  const load = useCallback(() => api<Run[]>("/sync/runs?limit=40").then(setRuns).catch(() => {}), []);
  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, [load]);

  async function syncNow() {
    await api("/sync", { method: "POST" });
    setQueued(true);
  }

  return (
    <div className="card space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">Синхронизация</h2>
        <button className="btn-ghost" onClick={syncNow}>🔄 Синхронизировать сейчас</button>
      </div>
      {queued && <Notice tone="info">Поставлено в очередь — начнётся в течение 30 секунд. Журнал обновляется автоматически.</Notice>}
      <p className="text-xs text-slate-500">Автоматически: заказы FBS и остатки — каждые 10 минут, товары и продажи — каждые 30 минут, расходы — каждый час, полная перезагрузка за 90 дней — ночью.</p>
      <div className="overflow-x-auto">
        {!runs ? <Spinner /> : !runs.length ? <Empty>Синхронизаций ещё не было</Empty> : (
          <table className="tbl">
            <thead><tr><th>Время</th><th>Что</th><th>Магазин</th><th>Статус</th><th className="num">Строк</th></tr></thead>
            <tbody>
              {runs.map((r) => (
                <tr key={r.id}>
                  <td className="whitespace-nowrap">{dt(r.started_at)}</td>
                  <td>{ENTITY[r.entity] ?? r.entity}</td>
                  <td>{r.shop ?? "—"}</td>
                  <td>
                    <Badge tone={r.status === "ok" ? "green" : r.status === "error" ? "red" : "blue"}>{r.status === "ok" ? "ОК" : r.status === "error" ? "Ошибка" : "Идёт"}</Badge>
                    {r.error && <div className="mt-1 max-w-md text-xs text-red-600">{r.error}</div>}
                  </td>
                  <td className="num">{num(r.rows)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

function UsersSection() {
  const { user } = useApp();
  const [users, setUsers] = useState<U[] | null>(null);
  const [form, setForm] = useState({ login: "", password: "", full_name: "", role: "manager" });
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => api<U[]>("/users").then(setUsers).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);

  async function add(e: React.FormEvent) {
    e.preventDefault(); setError(null);
    try { await api("/users", { method: "POST", json: form }); setForm({ login: "", password: "", full_name: "", role: "manager" }); await load(); }
    catch (err) { setError((err as Error).message); }
  }
  async function patch(u: U, body: object) {
    setError(null);
    try { await api(`/users/${u.id}`, { method: "PATCH", json: body }); await load(); } catch (err) { setError((err as Error).message); }
  }

  return (
    <div className="card space-y-3">
      <h2 className="font-semibold">Пользователи</h2>
      <p className="text-sm text-slate-500">Менеджер видит продажи, остатки и заказы, но не видит себестоимость, прибыль и партии.</p>
      {!users ? <Spinner /> : users.map((u) => (
        <div key={u.id} className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 py-2 text-sm">
          <div><span className="font-medium">{u.full_name || u.login}</span> <span className="text-xs text-slate-400">{u.login}</span>{!u.is_active && <Badge tone="red">отключён</Badge>}</div>
          {u.id !== user.id && (
            <div className="flex flex-wrap gap-2">
              <select className="input w-auto py-1" value={u.role} onChange={(e) => patch(u, { role: e.target.value })}><option value="owner">Владелец</option><option value="manager">Менеджер</option></select>
              <button className="btn-ghost py-1" onClick={() => { const p = prompt("Новый пароль (не короче 8 символов):"); if (p) patch(u, { password: p }); }}>Сменить пароль</button>
              <button className="btn-ghost py-1" onClick={() => patch(u, { is_active: !u.is_active })}>{u.is_active ? "Отключить" : "Включить"}</button>
            </div>
          )}
        </div>
      ))}
      <form onSubmit={add} className="grid gap-2 sm:grid-cols-5">
        <input className="input" placeholder="Логин" value={form.login} onChange={(e) => setForm({ ...form, login: e.target.value })} required />
        <input className="input" placeholder="Имя" value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} />
        <input className="input" type="password" autoComplete="new-password" placeholder="Пароль (8+ символов)" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required />
        <select className="input" value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value })}><option value="manager">Менеджер</option><option value="owner">Владелец</option></select>
        <button className="btn-primary">Добавить</button>
      </form>
      <ErrorBox error={error} />
    </div>
  );
}

function PasswordSection() {
  const [f, setF] = useState({ old_password: "", new_password: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  async function save(e: React.FormEvent) {
    e.preventDefault(); setError(null); setMsg(null);
    try { await api("/auth/password", { method: "POST", json: f }); setMsg("Пароль изменён"); setF({ old_password: "", new_password: "" }); }
    catch (err) { setError((err as Error).message); }
  }
  return (
    <form onSubmit={save} className="card space-y-2">
      <h2 className="font-semibold">Мой пароль</h2>
      <div className="grid gap-2 sm:grid-cols-3">
        <input className="input" type="password" autoComplete="current-password" placeholder="Текущий пароль" value={f.old_password} onChange={(e) => setF({ ...f, old_password: e.target.value })} required />
        <input className="input" type="password" autoComplete="new-password" placeholder="Новый пароль" value={f.new_password} onChange={(e) => setF({ ...f, new_password: e.target.value })} required />
        <button className="btn-ghost">Сменить</button>
      </div>
      <ErrorBox error={error} />
      {msg && <Notice tone="ok">{msg}</Notice>}
    </form>
  );
}

export default function SettingsPage() {
  const { isOwner } = useApp();
  return (
    <div className="space-y-4">
      <PageTitle title="Настройки" />
      {isOwner && <KeysSection />}
      {isOwner && <CabinetSection />}
      <SyncSection />
      {isOwner && <UsersSection />}
      <PasswordSection />
    </div>
  );
}
