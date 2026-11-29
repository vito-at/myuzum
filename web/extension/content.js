// Выполняет запросы к API кабинета изнутри вкладки seller.uzum.uz — так же, как это делает сам кабинет.
if (!window.__pixelonSlotRobot) {
  window.__pixelonSlotRobot = true;
  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (!msg || msg.type !== "cabinetFetch") return;
    fetch("https://api-seller.uzum.uz/api" + msg.path, {
      method: msg.method || "GET",
      credentials: "include",
      headers: {
        Accept: "application/json",
        "Accept-Language": "ru-RU",
        "Content-Type": "application/json",
        Authorization: msg.token,
      },
      body: msg.body ? JSON.stringify(msg.body) : undefined,
    })
      .then(async (r) => {
        const text = await r.text();
        let body = null;
        try { body = JSON.parse(text); } catch {}
        sendResponse({ ok: r.ok, status: r.status, body, text: text.slice(0, 300) });
      })
      .catch((e) => sendResponse({ ok: false, status: 0, text: String(e) }));
    return true; // ответ асинхронный
  });
}
