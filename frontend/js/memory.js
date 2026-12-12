/* ===== Memory view ===== */
const PATTERN_LABEL = { acs_atypical: "atypical heart attack", stroke: "stroke", surge_early: "open surge early",
  neutropenic_fever: "neutropenic fever", danger: "danger-zone vitals", resources: "resource count", life: "life threat" };

const Mem = {
  async load() {
    const d = await API.get("/api/memory");
    this.renderEpisodes(d.episodes);
    this.renderSTM(d.stm);
  },
  renderEpisodes(eps) {
    $("#episodes").innerHTML = eps.length ? eps.slice().reverse().map(e => `<div class="episode">
      <div class="eh"><span class="tag">${esc(e.id)}</span><b>${esc(e.agent)}</b><span class="tag" style="background:#fce7f3;color:#9d174d">${esc(PATTERN_LABEL[e.pattern] || e.pattern)}</span>
      <span class="muted" style="margin-left:auto">${esc(e.time)} · ${esc(e.session)}</span></div>
      <p>${esc(e.lesson)}</p></div>`).join("")
      : '<div class="empty">Episodic memory is empty. Run the live demo: when the Safety Auditor corrects a decision, a lesson is stored here.</div>';
  },
  renderSTM(stm) {
    if (!stm || !stm.length) { $("#stm").innerHTML = '<div class="empty">Run the live demo to fill the agents\' working memory.</div>'; return; }
    $("#stm").innerHTML = stm.map(a => {
      const slots = [...a.items];
      while (slots.length < 8) slots.push(null);
      return `<div class="stm-row"><div><b>${AGENTS[a.name].ico} ${esc(a.name)}</b><div class="muted">${a.items.length}/8 items</div></div>
        <div class="stm-slots">${slots.map(it => it ? `<div class="slot f" title="${esc(JSON.stringify(it.content))}"><b>${esc(it.kind)} · t${it.tick}</b>${esc(this.short(it))}</div>` : '<div class="slot"></div>').join("")}</div></div>`;
    }).join("");
  },
  short(it) {
    const c = it.content;
    if (c.patient_id && c.esi) return `${c.patient_id} ESI ${c.esi}${c.location ? " → " + c.location : ""}${c.verdict ? " " + c.verdict : ""}`;
    if (c.patient_id && c.vitals) return `${c.patient_id} HR ${c.vitals.hr} SBP ${c.vitals.sbp}`;
    if (c.occupancy !== undefined) return `occupancy ${Math.round(c.occupancy * 100)}%, ${c.waiting} waiting`;
    return JSON.stringify(c).slice(0, 60);
  },
  async reset() {
    if (!confirm("Delete all episodes from episodic memory?")) return;
    await API.post("/api/memory/reset"); this.load(); UI.toast("Episodic memory cleared");
  },
  async search() {
    const q = $("#mem-q").value;
    const d = await API.post("/api/memory/search", { query: q });
    const item = (title, text, score) => `<div class="episode"><div class="eh"><b>${esc(title)}</b><span class="muted" style="margin-left:auto">similarity ${score.toFixed(3)}</span></div>
      <p>${esc(text)}</p><div class="simbar"><div data-w="${Math.min(100, score * 100)}"></div></div></div>`;
    $("#mem-results").innerHTML = `<h4>Episodic memory</h4>` +
      (d.episodes.length ? d.episodes.map(e => item(e.id + " · " + e.agent, e.lesson, e.similarity)).join("") : '<div class="muted">no episodes stored</div>') +
      `<h4>Protocol knowledge base (RAG)</h4>` + d.protocols.map(p => item(p.payload.title, p.payload.text, p.score)).join("");
    setTimeout(() => $$("#mem-results .simbar div").forEach(b => b.style.width = b.dataset.w + "%"), 50);
  },
};
UI.on("view:memory", () => Mem.load());
UI.on("episodic", ev => { if ($("#view-memory").classList.contains("active")) Mem.renderEpisodes(ev.episodes); });
UI.on("memory", () => {
  if (!$("#view-memory").classList.contains("active")) return;
  clearTimeout(Mem._t); Mem._t = setTimeout(() => Mem.load(), 400);
});
