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

type Learned = Record<string, { path: string; body: Record<string, unknown>; at: string }>;
type Ext = { exists: boolean; online: boolean; configured: boolean; key_hint?: string; version?: string | null; last_seen_at?: string | null; message: string; learned?: Learned };

function ExtensionSection() {
  const [ext, setExt] = useState<Ext | null>(null);
  const [newKey, setNewKey] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => api<Ext>("/extension").then(setExt).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); const t = setInterval(load, 20000); return () => clearInterval(t); }, [load]);

  async function createKey() {
    if (ext?.exists && !newKey) {
      const ok = window.confirm("Создать новый ключ? Старый перестанет работать — его нужно будет заменить в расширении.");
      if (!ok) return;
    }
    setError(null); setCopied(false);
    try { setNewKey((await api<{ key: string }>("/extension/key", { method: "POST" })).key); await load(); }
    catch (e) { setError((e as Error).message); }
  }
  async function copy() {
    if (!newKey) return;
    try { await navigator.clipboard.writeText(newKey); setCopied(true); } catch { setCopied(false); }
  }

  return (
    <div className="card space-y-3">
      <h2 className="font-semibold">Робот слотов — расширение Chrome</h2>
      <p className="text-sm text-slate-500">
        Кабинет Uzum не пускает запросы с серверов, поэтому слоты FBO ловит расширение в вашем Chrome — от имени вашего обычного входа в кабинет.
        Пока компьютер включён и открыта вкладка seller.uzum.uz, робот проверяет слоты каждые 30 секунд.
      </p>
      {ext && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 p-3 text-sm">
          <div>
            <div className="font-medium">{ext.exists ? `Ключ …${ext.key_hint}` : "Ключ ещё не создан"}{ext.version ? <span className="text-xs text-slate-400"> · версия {ext.version}</span> : null}</div>
            <div className="text-xs text-slate-500">{ext.exists ? `Последняя связь: ${dt(ext.last_seen_at)}` : "Создайте ключ и вставьте его в расширение"}</div>
          </div>
          <Badge tone={ext.configured ? "green" : ext.online ? "amber" : "red"}>{ext.message}</Badge>
        </div>
      )}
      {ext?.exists && (
        <div className="rounded-lg border border-slate-200 p-3 text-sm">
          <div className="font-medium">Форматы запросов, перенятые у кабинета</div>
          {ext.learned && Object.keys(ext.learned).length ? (
            <ul className="mt-1 space-y-1">
              {Object.entries(ext.learned).map(([k, v]) => {
                const [shop, kind] = k.split("|");
                return (
                  <li key={k}>
                    <details>
                      <summary className="cursor-pointer text-slate-600">Магазин {shop}: {kind === "get" ? "поиск слотов" : "перенос поставки"} · {dt(v.at)}</summary>
                      <pre className="mt-1 overflow-x-auto rounded bg-slate-50 p-2 text-xs">{v.path}{"\n"}{JSON.stringify(v.body, null, 1)}</pre>
                    </details>
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="mt-1 text-slate-500">Пока нет. Откройте в кабинете Uzum смену даты у любой поставки (для каждого магазина) — робот запомнит, как кабинет запрашивает слоты, и будет делать так же.</p>
          )}
        </div>
      )}
      <ol className="list-decimal space-y-1 pl-5 text-sm text-slate-600">
        <li><a className="text-brand-700 underline" href="/myuzum-slot-robot.zip">Скачайте расширение</a> и распакуйте архив в отдельную папку (например, Документы\myuzum-robot).</li>
        <li>В Chrome откройте адрес <code>chrome://extensions</code>, справа вверху включите <b>«Режим разработчика»</b>.</li>
        <li>Нажмите <b>«Загрузить распакованное»</b> и выберите распакованную папку.</li>
        <li>Нажмите кнопку ниже, скопируйте ключ и вставьте его в открывшиеся настройки расширения.</li>
        <li>Откройте seller.uzum.uz (лучше под сотрудником-роботом) и не закрывайте вкладку.</li>
        <li>Один раз откройте в кабинете смену даты у поставки каждого магазина — робот перенимет формат запроса.</li>
      </ol>
      <div className="flex flex-wrap gap-2">
        <button className="btn-primary" onClick={createKey}>{ext?.exists ? "Создать новый ключ" : "Создать ключ"}</button>
      </div>
      {newKey && (
        <div className="space-y-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm">
          <div>Ключ показан <b>один раз</b>. Вставьте его в настройки расширения и никому не отправляйте.</div>
          <div className="flex flex-wrap gap-2">
            <input className="input font-mono" readOnly value={newKey} onFocus={(e) => e.currentTarget.select()} />
            <button className="btn-ghost" onClick={copy}>{copied ? "Скопировано" : "Скопировать"}</button>
          </div>
        </div>
      )}
      <ErrorBox error={error} />
    </div>
  );
}

type Tg = { bot_configured: boolean; bot_username: string | null; bot_error: string | null; linked: boolean };

function TelegramSection() {
  const [tg, setTg] = useState<Tg | null>(null);
  const [token, setToken] = useState("");
  const [link, setLink] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => api<Tg>("/telegram").then(setTg).catch((e) => setError(e.message)), []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {  // ждём, пока владелец нажмёт Start в боте
    if (!link || tg?.linked) return;
    const t = setInterval(load, 4000);
    return () => clearInterval(t);
  }, [link, tg?.linked, load]);

  async function run(fn: () => Promise<void>) {
    setBusy(true); setError(null); setMsg(null);
    try { await fn(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  const saveBot = (e: React.FormEvent) => { e.preventDefault(); run(async () => {
    await api("/telegram/bot", { method: "PUT", json: { token } }); setToken(""); await load();
  }); };
  const connect = () => run(async () => {
    const r = await api<{ url: string }>("/telegram/link", { method: "POST" });
    setLink(r.url);
    window.open(r.url, "_blank", "noopener");
  });

  return (
    <div className="card space-y-3">
      <h2 className="font-semibold">Telegram-уведомления</h2>
      <p className="text-sm text-slate-500">Бот напишет вам, когда робот поймает слот поставки или остановит задание, и каждый день в 21:00 пришлёт итоги дня. Команды в боте: /today, /week, /month, /stock.</p>
      {!tg ? <Spinner /> : !tg.bot_configured ? (
        <>
          <ol className="list-decimal space-y-1 pl-5 text-sm text-slate-600">
            <li>Откройте в Telegram <a className="text-brand-700 underline" href="https://t.me/BotFather" target="_blank" rel="noopener">@BotFather</a> и отправьте команду <code>/newbot</code>.</li>
            <li>Придумайте название (например, «MyUzum уведомления») и имя, оканчивающееся на <code>bot</code> (например, <code>myuzum_notify_bot</code>).</li>
            <li>BotFather пришлёт токен вида <code>123456789:AA…</code> — скопируйте его и вставьте ниже. Никому больше его не отправляйте.</li>
          </ol>
          <form onSubmit={saveBot} className="grid gap-2 sm:grid-cols-[1fr_auto]">
            <input className="input" type="password" autoComplete="off" placeholder="Токен бота из @BotFather" value={token} onChange={(e) => setToken(e.target.value)} required />
            <button className="btn-primary" disabled={busy}>{busy ? "Проверяем…" : "Подключить бота"}</button>
          </form>
        </>
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 p-3 text-sm">
            <div>
              Бот <a className="font-medium text-brand-700 underline" href={`https://t.me/${tg.bot_username}`} target="_blank" rel="noopener">@{tg.bot_username}</a>
              {tg.bot_error && <div className="mt-1 text-xs text-red-600">{tg.bot_error}</div>}
            </div>
            <Badge tone={tg.linked ? "green" : "amber"}>{tg.linked ? "Ваш Telegram подключён" : "Telegram ещё не подключён"}</Badge>
          </div>
          <div className="flex flex-wrap gap-2">
            {tg.linked ? (
              <>
                <button className="btn-ghost" disabled={busy} onClick={() => run(async () => { await api("/telegram/test", { method: "POST" }); setMsg("Тестовое сообщение отправлено — проверьте Telegram."); })}>Отправить тест</button>
                <button className="btn-ghost" disabled={busy} onClick={() => run(async () => { await api("/telegram/report", { method: "POST" }); setMsg("Итоги дня отправлены в Telegram."); })}>Прислать итоги дня сейчас</button>
                <button className="btn-ghost" disabled={busy} onClick={() => run(async () => { await api("/telegram/link", { method: "DELETE" }); setLink(null); await load(); })}>Отключить уведомления</button>
              </>
            ) : (
              <button className="btn-primary" disabled={busy} onClick={connect}>Подключить мой Telegram</button>
            )}
            <button className="btn-danger" disabled={busy} onClick={() => run(async () => { await api("/telegram/bot", { method: "DELETE" }); setLink(null); await load(); })}>Сменить бота</button>
          </div>
          {link && !tg.linked && (
            <Notice tone="info">
              В Telegram откроется ваш бот — нажмите <b>«Start»</b> (или «Запустить»). Если не открылся: <a className="underline" href={link} target="_blank" rel="noopener">открыть бота</a>. Ссылка действует 30 минут.
            </Notice>
          )}
        </>
      )}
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
      {isOwner && <ExtensionSection />}
      {isOwner && <TelegramSection />}
      <SyncSection />
      {isOwner && <UsersSection />}
      <PasswordSection />
    </div>
  );
}
