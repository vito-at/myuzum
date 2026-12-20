// MyUzum — робот слотов Uzum (фоновая часть).
// Берёт задания с сервера MyUzum, через открытую вкладку seller.uzum.uz смотрит свободные слоты FBO-поставки
// и, если сервер выбрал слот, переносит поставку и сообщает результат.
//
// Формат запросов слотов у разных складов разный, поэтому робот «учится у кабинета»: когда вы сами открываете
// смену даты поставки, расширение видит запрос, который отправляет сайт, и дальше отправляет такой же.

const VERSION = chrome.runtime.getManifest().version;
const DEFAULT_SERVER = "https://uzum.orienttravel.uz";
const CABINET_TAB = "https://seller.uzum.uz/*";
const API = "https://api-seller.uzum.uz/api";
const TICK_SECONDS = 30; // будильник Chrome — не чаще раза в 30 секунд
const DEFAULT_FAST_POLL = 3; // внутри одного прохода проверяем слоты каждые ~3 секунды
const SLOW_POLL = 15; // если кабинет ругается (429/5xx/сеть) — до конца прохода проверяем реже
// Кабинет ищет слоты не «с этой секунды», а с «сейчас + 1 час» (иначе отвечает Validation failed).
const MIN_LEAD_MS = 60 * 60 * 1000;
const LEAD_BUFFER_MS = 2 * 60 * 1000;

// --- вход в кабинет: берём токен из запросов, которые сам кабинет отправляет в API
chrome.webRequest.onSendHeaders.addListener(
  (d) => {
    if (d.url.includes("/seller-openapi/")) return;
    const h = (d.requestHeaders || []).find((x) => x.name.toLowerCase() === "authorization");
    if (h && /^Bearer\s+\S{10,}/i.test(h.value)) {
      chrome.storage.session.set({ cabinetToken: h.value, tokenSeenAt: Date.now() });
    }
  },
  { urls: [API + "/*"] },
  ["requestHeaders", "extraHeaders"],
);

// --- обучение: запоминаем, как сам кабинет запрашивает и меняет слоты
const ownRequests = new Map(); // наши собственные запросы не путаем с запросами сайта

chrome.webRequest.onBeforeRequest.addListener(
  (d) => {
    if (d.method !== "POST" || !/\/time-slot\/(get|set)(\?|$)/.test(d.url)) return;
    const n = ownRequests.get(d.url) || 0;
    if (n > 0) {
      ownRequests.set(d.url, n - 1);
      return;
    }
    const raw = d.requestBody && d.requestBody.raw && d.requestBody.raw[0] && d.requestBody.raw[0].bytes;
    if (!raw) return;
    let body;
    try { body = JSON.parse(new TextDecoder().decode(raw)); } catch { return; }
    learn(d.url, body);
  },
  { urls: [API + "/seller/*"] },
  ["requestBody"],
);

async function learn(url, body) {
  const path = url.replace(API, "").split("?")[0];
  const m = path.match(/\/shop\/(\d+)\/.*time-slot\/(get|set)$/);
  if (!m) return;
  const [, shopId, kind] = m;
  const entry = { path, body, at: Date.now() };
  if (Number.isFinite(body.timeFrom)) entry.timeOffset = body.timeFrom - Date.now(); // насколько вперёд смотрит кабинет
  const { learned = {} } = await chrome.storage.local.get("learned");
  learned[`${shopId}|${kind}`] = entry;
  for (const id of Array.isArray(body.invoiceIds) ? body.invoiceIds : []) learned[`${shopId}|${kind}|${id}`] = entry;
  await chrome.storage.local.set({ learned });
  try {
    const cfg = await config();
    if (cfg.extKey) await server(cfg, "/api/ext/learned", { shop_id: Number(shopId), kind, path, body });
  } catch {}
}

function template(learned, shopId, kind, invoiceId) {
  return learned[`${shopId}|${kind}|${invoiceId}`] || learned[`${shopId}|${kind}`] || null;
}

// --- расписание
function schedule() {
  chrome.alarms.create("tick", { periodInMinutes: TICK_SECONDS / 60 });
}
chrome.runtime.onInstalled.addListener((d) => {
  schedule();
  if (d.reason === "install") chrome.runtime.openOptionsPage();
});
chrome.runtime.onStartup.addListener(schedule);
chrome.alarms.onAlarm.addListener((a) => a.name === "tick" && tick());
chrome.runtime.onMessage.addListener((msg, _s, send) => {
  if (msg && msg.type === "tickNow") {
    tick().then(() => send({ ok: true }));
    return true;
  }
});

async function config() {
  const c = await chrome.storage.local.get(["serverUrl", "extKey"]);
  return { serverUrl: (c.serverUrl || DEFAULT_SERVER).replace(/\/+$/, ""), extKey: c.extKey || "" };
}

async function server(cfg, path, body) {
  const r = await fetch(cfg.serverUrl + path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "X-Extension-Key": cfg.extKey, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (r.status === 401) throw new Error("Сервер MyUzum не принял ключ расширения — создайте новый в «Настройках»");
  if (!r.ok) throw new Error("Сервер MyUzum: HTTP " + r.status);
  return r.json();
}

async function cabinet(tabId, method, path, body, token) {
  const url = API + path;
  if (method === "POST") ownRequests.set(url, (ownRequests.get(url) || 0) + 1);
  const msg = { type: "cabinetFetch", method, path, body, token };
  try {
    return await chrome.tabs.sendMessage(tabId, msg);
  } catch {
    // вкладка открыта до установки расширения — подключаем скрипт и пробуем ещё раз
    await chrome.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
    return chrome.tabs.sendMessage(tabId, msg);
  }
}

async function setStatus(patch) {
  const { status = {} } = await chrome.storage.local.get("status");
  const next = { ...status, ...patch, time: Date.now() };
  await chrome.storage.local.set({ status: next });
  const bad = next.level === "error";
  chrome.action.setBadgeText({ text: bad ? "!" : next.hunts ? String(next.hunts) : "" });
  chrome.action.setBadgeBackgroundColor({ color: bad ? "#dc2626" : "#4f46e5" });
}

function notify(title, message) {
  chrome.notifications.create({ type: "basic", iconUrl: "icon128.png", title, message, priority: 2 });
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// Поставка глазами кабинета: сколько изменений даты осталось, текущий слот и склад
async function cabinetInvoice(tabId, h, token) {
  const list = await cabinet(tabId, "GET", `/seller/shop/${h.uzum_shop_id}/invoice?page=0&size=50`, null, token);
  const own = list && list.ok && Array.isArray(list.body) ? list.body.find((i) => i.id === h.uzum_invoice_id) : null;
  const info = {};
  if (own) {
    if (Number.isInteger(own.remainingAmountOfUpdates)) info.remaining_updates = own.remainingAmountOfUpdates;
    const cur = own.timeSlotReservation;
    if (cur && cur.status === "RESERVED" && Number.isFinite(cur.timeFrom)) {
      info.current_from = cur.timeFrom;
      info.current_to = cur.timeTo;
    }
  }
  return {
    info,
    found: !!own,
    stockId: own && own.stock && Number.isFinite(own.stock.id) ? own.stock.id : h.stock_id,
    pool: own && own.stock && own.stock.poolSource ? own.stock.poolSource : h.pool_source,
  };
}

// Одна проверка одного задания. Возвращает true, если задание больше проверять не нужно.
async function checkHunt(cfg, tabId, token, h, inv, learned) {
  const tGet = template(learned, h.uzum_shop_id, "get", h.uzum_invoice_id);
  const getPath = tGet ? tGet.path : `/seller/shop/${h.uzum_shop_id}/v2/invoice/time-slot/get`;
  const lead = Math.max(MIN_LEAD_MS, (tGet && tGet.timeOffset) || 0) + LEAD_BUFFER_MS;
  // ищем от начала окна задания, если оно позже «сейчас + 1 час»: свободный слот до окна не заслонит нужный
  const windowStart = Array.isArray(h.allowed) && h.allowed.length ? h.allowed[0][0] : 0;
  const searchFrom = Math.max(Date.now() + lead, windowStart);
  const getBody = tGet
    ? { ...tGet.body, invoiceIds: [h.uzum_invoice_id], ...("timeFrom" in tGet.body ? { timeFrom: searchFrom } : {}) }
    : { invoiceIds: [h.uzum_invoice_id], poolSource: inv.pool, timeFrom: searchFrom };

  const res = await cabinet(tabId, "POST", getPath, getBody, token);
  if (!res || !res.ok) {
    const status = res ? res.status : 0;
    if (status === 401 || status === 403) await chrome.storage.session.remove("cabinetToken");
    const hint = status === 400 && !tGet
      ? " Откройте в кабинете смену даты у этой поставки один раз — робот перенимет формат запроса."
      : "";
    const sent = ` [запрос: ${JSON.stringify(getBody)}${inv.found ? "" : "; поставка не найдена в списке кабинета"}]`;
    await server(cfg, `/api/ext/hunts/${h.hunt_id}/slots`,
      { error: `HTTP ${status} ${res ? res.text : ""}${sent}${hint}`.trim(), ...inv.info });
    if (status === 0 || status === 429 || status >= 500) h.slowDown = true;
    return false;
  }
  const payload = res.body && res.body.payload;
  const raw = Array.isArray(payload) ? payload : (payload && payload.timeSlots) || [];
  const slots = raw
    .filter((s) => s && Number.isFinite(s.timeFrom) && Number.isFinite(s.timeTo))
    .map((s) => ({ timeFrom: s.timeFrom, timeTo: s.timeTo }));
  // Решаем на месте: самый ранний слот внутри окна, отличный от текущего — и сразу бронируем,
  // а серверу сообщаем уже после (так быстрее на круг до сервера, когда слот живёт секунды).
  const current = inv.info.current_from || h.current_from;
  const local = (h.allowed || []).length
    ? slots.filter((s) => s.timeFrom !== current && h.allowed.some(([a, b, c]) => a <= s.timeFrom && s.timeFrom < b && s.timeTo <= c))
      .sort((x, y) => x.timeFrom - y.timeFrom)[0]
    : null;
  let decision;
  if (local) {
    decision = { book: local };
  } else {
    decision = await server(cfg, `/api/ext/hunts/${h.hunt_id}/slots`, { slots, ...inv.info });
    if (decision.closed) return true;
    if (!decision.book) return false;
  }

  // формат переноса: перенятый у кабинета для этой поставки, для магазина или стандартный
  const tSetOwn = learned[`${h.uzum_shop_id}|set|${h.uzum_invoice_id}`];
  const tSet = tSetOwn || learned[`${h.uzum_shop_id}|set`] || null;
  const setPath = tSet ? tSet.path : getPath.replace(/\/get$/, "/set");
  let setBody;
  if (tSet) {
    setBody = { ...tSet.body, invoiceIds: [h.uzum_invoice_id], timeFrom: decision.book.timeFrom };
    if ("timeTo" in tSet.body) setBody.timeTo = decision.book.timeTo;
    if ("stockId" in tSet.body && !tSetOwn) setBody.stockId = inv.stockId; // склад этой поставки, а не чужой
  } else {
    // формата переноса ещё не видели: берём перенятый формат поиска (те же поля склада/пула) + выбранный слот и склад
    const base = tGet ? { ...tGet.body } : { poolSource: inv.pool };
    setBody = { ...base, timeFrom: decision.book.timeFrom, invoiceIds: [h.uzum_invoice_id], stockId: inv.stockId };
  }

  const set = await cabinet(tabId, "POST", setPath, setBody, token);
  const list = set && set.ok && set.body && Array.isArray(set.body.payload) ? set.body.payload : [];
  const own = list.find((i) => i.id === h.uzum_invoice_id);
  const r = own && own.timeSlotReservation;
  if (r && r.timeFrom === decision.book.timeFrom) {
    await server(cfg, `/api/ext/hunts/${h.hunt_id}/result`, { ok: true, timeFrom: r.timeFrom, timeTo: r.timeTo });
    if (local) server(cfg, `/api/ext/hunts/${h.hunt_id}/slots`, { slots, ...inv.info }).catch(() => {});
    const when = new Date(r.timeFrom).toLocaleString("ru-RU", { timeZone: "Asia/Tashkent", dateStyle: "short", timeStyle: "short" });
    notify("Поставка перенесена", `Поставка №${h.invoice_number || h.uzum_invoice_id} → ${when}`);
    return true;
  }
  const err = set && !set.ok
    ? `HTTP ${set.status} ${set.text} [запрос: ${JSON.stringify(setBody)}]`
    : "кабинет не подтвердил перенос";
  await server(cfg, `/api/ext/hunts/${h.hunt_id}/result`, { ok: false, error: err });
  return false;
}

let running = false;

async function tick() {
  if (running) return;
  running = true;
  const started = Date.now();
  try {
    const cfg = await config();
    if (!cfg.extKey) {
      await setStatus({ level: "error", message: "Укажите ключ расширения в настройках (правый клик по значку → Параметры)" });
      return;
    }
    const tabs = await chrome.tabs.query({ url: CABINET_TAB });
    const tab = tabs.find((t) => !t.discarded) || null;
    const { cabinetToken } = await chrome.storage.session.get("cabinetToken");

    let message = "Работает";
    if (!tab) message = "Откройте вкладку seller.uzum.uz";
    else if (!cabinetToken) message = "Обновите вкладку seller.uzum.uz (F5)";
    await server(cfg, "/api/ext/heartbeat", { version: VERSION, token_ok: !!cabinetToken, tab_open: !!tab, message });
    if (!tab || !cabinetToken) {
      await setStatus({ level: "error", message, hunts: 0 });
      return;
    }

    const resp = await server(cfg, "/api/ext/hunts");
    let pause = Math.max(2, resp.fast_poll_seconds || DEFAULT_FAST_POLL) * 1000;
    let active = resp.hunts;
    const invoices = new Map();
    for (const h of active) {
      const inv = await cabinetInvoice(tab.id, h, cabinetToken);
      invoices.set(h.hunt_id, inv);
    }
    await setStatus({ level: "ok", message: active.length ? "Ловлю слоты" : "Активных заданий нет", hunts: active.length });

    // Несколько быстрых кругов внутри одного прохода: ближайшие слоты появляются и исчезают за секунды
    while (active.length) {
      const { learned = {} } = await chrome.storage.local.get("learned");
      const still = [];
      for (const h of active) {
        const inv = invoices.get(h.hunt_id);
        if (inv.info.remaining_updates === 0) {
          await server(cfg, `/api/ext/hunts/${h.hunt_id}/slots`, { slots: [], ...inv.info });
          continue;
        }
        const done = await checkHunt(cfg, tab.id, cabinetToken, h, inv, learned);
        if (!done) still.push(h);
      }
      if (still.some((h) => h.slowDown)) pause = SLOW_POLL * 1000;
      active = still;
      if (Date.now() - started + pause > (TICK_SECONDS - 2) * 1000) break;
      await sleep(pause);
    }
  } catch (e) {
    await setStatus({ level: "error", message: String(e.message || e) });
  } finally {
    running = false;
  }
}
