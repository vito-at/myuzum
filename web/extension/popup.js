async function render() {
  const { status } = await chrome.storage.local.get("status");
  const st = document.getElementById("st");
  if (!status) { st.textContent = "Ещё не запускался"; return; }
  st.textContent = status.message;
  st.className = "st" + (status.level === "error" ? " error" : "");
  const t = new Date(status.time).toLocaleTimeString("ru-RU");
  document.getElementById("meta").textContent = `Последняя проверка: ${t}` + (status.hunts ? ` · заданий: ${status.hunts}` : "");
}
document.getElementById("run").addEventListener("click", async () => {
  document.getElementById("st").textContent = "Проверяю…";
  await chrome.runtime.sendMessage({ type: "tickNow" });
  render();
});
document.getElementById("opts").addEventListener("click", (e) => { e.preventDefault(); chrome.runtime.openOptionsPage(); });
render();
