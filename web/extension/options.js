const DEFAULT_SERVER = "https://uzum.orienttravel.uz";
const $ = (id) => document.getElementById(id);

function show(text, ok) {
  const m = $("msg");
  m.style.display = "block";
  m.className = ok ? "ok" : "err";
  m.textContent = text;
}

(async () => {
  const c = await chrome.storage.local.get(["serverUrl", "extKey"]);
  $("server").value = c.serverUrl || DEFAULT_SERVER;
  if (c.extKey) $("key").placeholder = "ключ сохранён (…" + c.extKey.slice(-4) + ")";
})();

$("save").addEventListener("click", async () => {
  const serverUrl = ($("server").value.trim() || DEFAULT_SERVER).replace(/\/+$/, "");
  const typed = $("key").value.trim();
  const stored = (await chrome.storage.local.get("extKey")).extKey || "";
  const extKey = typed || stored;
  if (!/^https?:\/\//.test(serverUrl)) return show("Адрес должен начинаться с https://", false);
  if (!extKey) return show("Вставьте ключ расширения", false);
  if (serverUrl !== DEFAULT_SERVER) {
    const granted = await chrome.permissions.request({ origins: [serverUrl + "/*"] });
    if (!granted) return show("Без разрешения на этот адрес расширение не сможет работать", false);
  }
  await chrome.storage.local.set({ serverUrl, extKey });
  try {
    const r = await fetch(serverUrl + "/api/ext/heartbeat", {
      method: "POST",
      headers: { "X-Extension-Key": extKey, "Content-Type": "application/json" },
      body: JSON.stringify({ version: chrome.runtime.getManifest().version }),
    });
    if (r.status === 401) return show("Система не приняла ключ. Создайте новый в «Настройках» и вставьте его.", false);
    if (!r.ok) return show("Система ответила ошибкой HTTP " + r.status, false);
    $("key").value = "";
    show("Готово! Расширение подключено. Откройте вкладку seller.uzum.uz — робот начнёт работу в течение 30 секунд.", true);
    chrome.runtime.sendMessage({ type: "tickNow" });
  } catch (e) {
    show("Не удалось связаться с системой: " + e.message, false);
  }
});
