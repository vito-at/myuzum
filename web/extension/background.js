// Pixelon — робот слотов Uzum (фоновая часть).
// Раз в 30 секунд: берёт задания с сервера Pixelon, через открытую вкладку seller.uzum.uz смотрит свободные
// слоты FBO-поставки и, если сервер выбрал слот, переносит поставку и сообщает результат.

const VERSION = chrome.runtime.getManifest().version;
const DEFAULT_SERVER = "https://uzum.orienttravel.uz";
const CABINET_TAB = "https://seller.uzum.uz/*";

// --- вход в кабинет: берём токен из запросов, которые сам кабинет отправляет в API
chrome.webRequest.onSendHeaders.addListener(
  (d) => {
    if (d.url.includes("/seller-openapi/")) return;
    const h = (d.requestHeaders || []).find((x) => x.name.toLowerCase() === "authorization");
    if (h && /^Bearer\s+\S{10,}/i.test(h.value)) {
      chrome.storage.session.set({ cabinetToken: h.value, tokenSeenAt: Date.now() });
    }
  },
  { urls: ["https://api-seller.uzum.uz/api/*"] },
  ["requestHeaders", "extraHeaders"],
);

function schedule() {
  chrome.alarms.create("tick", { periodInMinutes: 0.5 });
}
chrome.runtime.onInstalled.addListener(() => {
  schedule();
  chrome.runtime.openOptionsPage();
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
  if (r.status === 401) throw new Error("Сервер Pixelon не принял ключ расширения — создайте новый в «Настройках»");
  if (!r.ok) throw new Error("Сервер Pixelon: HTTP " + r.status);
  return r.json();
}

async function cabinet(tabId, method, path, body, token) {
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

let running = false;

async function tick() {
  if (running) return;
  running = true;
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

    const { hunts } = await server(cfg, "/api/ext/hunts");
    for (const h of hunts) {
      const base = `/seller/shop/${h.uzum_shop_id}/v2/invoice/time-slot`;
      // Поставка глазами кабинета: сколько изменений даты осталось и текущий слот
      const info = {};
      const list = await cabinet(tab.id, "GET", `/seller/shop/${h.uzum_shop_id}/invoice?page=0&size=50`, null, cabinetToken);
      const own = list && list.ok && Array.isArray(list.body) ? list.body.find((i) => i.id === h.uzum_invoice_id) : null;
      if (own) {
        if (Number.isInteger(own.remainingAmountOfUpdates)) info.remaining_updates = own.remainingAmountOfUpdates;
        const cur = own.timeSlotReservation;
        if (cur && cur.status === "RESERVED" && Number.isFinite(cur.timeFrom)) {
          info.current_from = cur.timeFrom;
          info.current_to = cur.timeTo;
        }
      }
      // склад и его тип берём из кабинета — у разных складов они разные
      const stockId = own && own.stock && Number.isFinite(own.stock.id) ? own.stock.id : h.stock_id;
      const pool = own && own.stock && own.stock.poolSource ? own.stock.poolSource : h.pool_source;
      if (info.remaining_updates === 0) {
        await server(cfg, `/api/ext/hunts/${h.hunt_id}/slots`, { slots: [], ...info });
        continue;
      }
      const res = await cabinet(tab.id, "POST", base + "/get", {
        invoiceIds: [h.uzum_invoice_id], poolSource: pool, timeFrom: Date.now(),
      }, cabinetToken);
      if (!res || !res.ok) {
        const status = res ? res.status : 0;
        if (status === 401 || status === 403) await chrome.storage.session.remove("cabinetToken");
        const sent = `[магазин ${h.uzum_shop_id}, поставка ${h.uzum_invoice_id}, склад ${stockId}, тип ${pool}${own ? "" : ", в списке кабинета не найдена"}]`;
        await server(cfg, `/api/ext/hunts/${h.hunt_id}/slots`, { error: `HTTP ${status} ${res ? res.text : ""} ${sent}`.trim(), ...info });
        continue;
      }
      const slots = ((res.body && res.body.payload && res.body.payload.timeSlots) || [])
        .filter((s) => Number.isFinite(s.timeFrom) && Number.isFinite(s.timeTo))
        .map((s) => ({ timeFrom: s.timeFrom, timeTo: s.timeTo }));
      const decision = await server(cfg, `/api/ext/hunts/${h.hunt_id}/slots`, { slots, ...info });
      if (!decision.book) continue;

      const set = await cabinet(tab.id, "POST", base + "/set", {
        timeFrom: decision.book.timeFrom, invoiceIds: [h.uzum_invoice_id], stockId, poolSource: pool,
      }, cabinetToken);
      const inv = set && set.ok && set.body && Array.isArray(set.body.payload)
        ? set.body.payload.find((i) => i.id === h.uzum_invoice_id) : null;
      const r = inv && inv.timeSlotReservation;
      if (r && r.timeFrom === decision.book.timeFrom) {
        await server(cfg, `/api/ext/hunts/${h.hunt_id}/result`, { ok: true, timeFrom: r.timeFrom, timeTo: r.timeTo });
        const when = new Date(r.timeFrom).toLocaleString("ru-RU", { timeZone: "Asia/Tashkent", dateStyle: "short", timeStyle: "short" });
        notify("Поставка перенесена", `Поставка №${h.invoice_number || h.uzum_invoice_id} → ${when}`);
      } else {
        const err = set && !set.ok ? `HTTP ${set.status} ${set.text}` : "кабинет не подтвердил перенос";
        await server(cfg, `/api/ext/hunts/${h.hunt_id}/result`, { ok: false, error: err });
      }
    }
    await setStatus({ level: "ok", message: hunts.length ? "Ловлю слоты" : "Активных заданий нет", hunts: hunts.length });
  } catch (e) {
    await setStatus({ level: "error", message: String(e.message || e) });
  } finally {
    running = false;
  }
}
