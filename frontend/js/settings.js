/* ===== AI connection view (read-only: the brain is fixed to Google Gemini) ===== */
const Settings = {
  render() {
    const c = UI.config;
    $("#set-model").textContent = "Google Gemini · " + c.model;
    $("#set-meta").textContent = `API key ${c.has_key ? c.key_hint : "missing"} · temperature ${c.temperature} · reasoning_effort ${c.reasoning_effort} · requests used this run: ${c.budget.used}/${c.budget.max}`;
  },
  async test() {
    $("#set-status").innerHTML = '<div class="spinner" style="margin:0"></div>';
    const d = await API.post("/api/llm/test");
    $("#set-status").innerHTML = d.ok
      ? `<span class="ok">✅ Connected to Gemini in ${d.seconds}s. Reply: “${esc(d.reply)}”</span>`
      : `<span class="bad">❌ ${esc(d.error)}</span>`;
  },
};
UI.on("view:settings", async () => { await UI.refreshConfig(); Settings.render(); });
