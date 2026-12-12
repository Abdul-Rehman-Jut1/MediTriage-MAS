/* ===== Reasoning Lab ===== */
const Lab = {
  caseId: "T2", tech: "cot", custom: null,

  init() {
    $("#lab-cases").innerHTML = UI.meta.cases.map(c => `
      <div class="case ${c.id === this.caseId ? "sel" : ""}" data-id="${c.id}">
        ${esiBadge(c.ground_truth)}<div><div class="cn">${c.id} · ${esc(c.name)}</div><div class="ct">${esc(c.trap)}</div></div></div>`).join("");
    $$("#lab-cases .case").forEach(el => el.onclick = () => { this.caseId = el.dataset.id; this.custom = null; this.refreshSel(); });
    $("#tech-grid").innerHTML = Object.entries(TECH_INFO).map(([k, v]) => `
      <div class="tech ${k === this.tech ? "sel" : ""}" data-t="${k}"><div class="tn">${v[0]}</div><div class="td">${v[1]}</div></div>`).join("");
    $$("#tech-grid .tech").forEach(el => el.onclick = () => { this.tech = el.dataset.t; this.refreshSel(); });
    this.refreshSel();
    // optional deep link, e.g. /?run=tot&case=T2#lab  (used for report screenshots)
    const q = new URLSearchParams(location.search);
    if (q.get("run")) { this.tech = q.get("run"); this.caseId = q.get("case") || this.caseId; this.refreshSel(); this.run(); }
  },
  patient() { return this.custom || UI.meta.cases.find(c => c.id === this.caseId); },
  refreshSel() {
    $$("#lab-cases .case").forEach(el => el.classList.toggle("sel", !this.custom && el.dataset.id === this.caseId));
    $$("#tech-grid .tech").forEach(el => el.classList.toggle("sel", el.dataset.t === this.tech));
    const p = this.patient();
    $("#lab-selected").textContent = `${TECH_INFO[this.tech][0]} on ${p.id} ${p.name}`;
    this.patientCard(p);
  },
  patientCard(p) {
    const v = p.vitals;
    const bad = { hr: v.hr > 100 || v.hr < 50, sbp: v.sbp < 90, rr: v.rr > 20 || v.rr < 10, spo2: v.spo2 < 92, temp: v.temp >= 38, gcs: v.gcs < 15, pain: v.pain >= 7 };
    const vit = [["HR", v.hr, "hr"], ["SBP", v.sbp, "sbp"], ["RR", v.rr, "rr"], ["SpO₂", v.spo2 + "%", "spo2"], ["Temp", v.temp + "°C", "temp"], ["GCS", v.gcs, "gcs"], ["Pain", v.pain + "/10", "pain"]]
      .map(([n, val, k]) => `<span class="${bad[k] ? "bad" : ""}">${n} ${val}</span>`).join("");
    $("#lab-patient-card").innerHTML = `<div class="pcard"><div>
      <h3 style="margin:0">🧑 ${esc(p.id)} · ${esc(p.name)} <span class="muted">${p.age}${p.sex}</span></h3>
      <div style="margin-top:4px">“${esc(p.complaint)}”</div>
      <div class="muted">Symptoms: ${esc(p.symptoms.join(", "))} · History: ${esc(p.history.join(", ") || "none")} · Workup: ${esc(p.workup.join(", "))}</div>
      <div class="vit">${vit}</div></div>
      <div class="truth"><small>ground truth</small>${esiBadge(p.ground_truth)}<div class="muted" style="max-width:220px;margin-top:6px">${esc((p.ground_truth_reason || []).join(" | "))}</div></div></div>`;
  },
  selectCustom() {
    const f = new FormData($("#custom-form")), g = k => f.get(k), list = k => g(k).split(",").map(s => s.trim()).filter(Boolean);
    this.customBody = { id: "CUSTOM", name: g("name"), age: +g("age"), sex: g("sex"), complaint: g("complaint"),
      symptoms: list("symptoms"), history: list("history"), workup: list("workup"),
      vitals: { hr: +g("hr"), sbp: +g("sbp"), rr: +g("rr"), spo2: +g("spo2"), temp: +g("temp"), gcs: +g("gcs"), pain: +g("pain") } };
    API.post("/api/lab/run", { patient: this.customBody, technique: "io" }).then(d => { this.custom = d.patient; this.refreshSel(); UI.toast("Custom patient ready"); });
  },
  body(tech) { return this.custom ? { patient: this.customBody, technique: tech } : { case_id: this.caseId, technique: tech }; },
  async run() {
    const out = $("#lab-output");
    out.innerHTML = `<div class="empty big"><div class="spinner"></div>${TECH_INFO[this.tech][0]} is thinking…</div>`;
    try {
      const d = await API.post("/api/lab/run", this.body(this.tech));
      if (d.error) throw new Error(d.error);
      Render.trace(out, d.result, { delay: 160 });
      out.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (e) { out.innerHTML = `<div class="empty big">❌ ${esc(e.message)}</div>`; }
  },
  async compareAll() {
    const out = $("#lab-output"), techs = UI.meta.required;
    out.innerHTML = `<h3>⚖ All techniques on ${esc(this.patient().id)}</h3><table class="tbl cmp-table"><thead><tr><th>Technique</th><th>Answer</th><th>Result</th><th>LLM calls</th><th>Tokens</th><th>Time (s)</th><th>Cost</th></tr></thead><tbody id="cmp-body"></tbody></table><p class="muted">Each run is stochastic: run it again and answers may change. The Evaluation page repeats every run to measure consistency.</p>`;
    const rows = [];
    for (const t of techs) {
      $("#cmp-body").insertAdjacentHTML("beforeend", `<tr id="cmp-${t}"><td>${TECH_INFO[t][0]}</td><td colspan="6"><span class="muted">running…</span></td></tr>`);
      const d = await API.post("/api/lab/run", this.body(t));
      const r = d.result; rows.push(r);
      const maxTok = Math.max(...rows.map(x => x.usage.tokens));
      $("#cmp-" + t).innerHTML = `<td><b>${TECH_INFO[t][0]}</b></td><td>${esiBadge(r.esi)}</td>
        <td>${r.ground_truth ? (r.correct ? '<span class="verdict ok">✔</span>' : '<span class="verdict bad">✘</span>') : "-"}</td>
        <td>${r.usage.calls}</td><td>${r.usage.tokens}</td><td>${r.seconds.toFixed(2)}</td>
        <td style="width:140px"><div class="bar" data-tok="${r.usage.tokens}" style="width:0"></div></td>`;
      $$("#cmp-body .bar").forEach(b => b.style.width = (b.dataset.tok / maxTok * 100) + "%");
    }
  },
};
UI.on("init", () => Lab.init());
