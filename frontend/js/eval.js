/* ===== Evaluation view ===== */
const CALLS_EST = { io: 1, fewshot_io: 1, cot: 1, fewshot_cot: 1, self_consistency: 4, tot: 8, react: 4, react_reflection: 5.5 };

const Eval = {
  init() {
    const def = new Set([...UI.meta.required, "fewshot_io"]);
    $("#ev-techs").innerHTML = Object.entries(TECH_INFO).map(([k, v]) =>
      `<label><input type="checkbox" value="${k}" ${def.has(k) ? "checked" : ""}> ${v[0]}${UI.meta.required.includes(k) ? "" : ' <span class="muted">(extra: few-shot vs zero-shot)</span>'}</label>`).join("");
    $("#ev-cases").innerHTML = UI.meta.cases.map(c => `<label><input type="checkbox" value="${c.id}" checked> ${c.id} ${esc(c.name)} ${esiBadge(c.ground_truth, "sm")}</label>`).join("");
    $$("#view-eval input").forEach(i => i.onchange = () => this.estimate());
    this.estimate();
  },
  sel(id) { return $$(`#${id} input:checked`).map(i => i.value); },
  estimate() {
    const t = this.sel("ev-techs"), c = this.sel("ev-cases"), r = +$("#ev-repeats").value || 1;
    const calls = Math.round(t.reduce((a, k) => a + CALLS_EST[k], 0) * c.length * r);
    $("#ev-estimate").innerHTML = `${t.length * c.length * r} runs · ≈${calls} LLM calls<br>Runs on the offline simulated LLM (Gemini is limited to ${UI.config.budget.max} requests per run), so it takes a few seconds.`;
  },
  async load() {
    const s = await API.get("/api/eval/status");
    if (s.status === "running") this.showProgress(s.done, s.total);
    if (s.result) this.render(s.result);
  },
  async run() {
    const d = await API.post("/api/eval/start", { techniques: this.sel("ev-techs"), cases: this.sel("ev-cases"), repeats: +$("#ev-repeats").value });
    if (!d.ok) return UI.toast("❌ " + esc(d.error));
    $("#ev-live").innerHTML = ""; this.showProgress(0, d.total);
  },
  stop() { API.post("/api/eval/stop"); },
  showProgress(done, total) {
    $("#ev-progress-card").style.display = ""; $("#ev-run").style.display = "none"; $("#ev-stop").style.display = "";
    $("#ev-bar").style.width = (total ? done / total * 100 : 0) + "%";
  },
  onProgress(ev) {
    this.showProgress(ev.done, ev.total);
    const r = ev.rec, live = $("#ev-live");
    live.insertAdjacentHTML("afterbegin", `<span class="${r.correct ? "ok" : "no"}">${TECH_INFO[r.technique][0]} · ${r.case} → ${r.esi ?? "?"}</span>`);
    while (live.children.length > 40) live.lastChild.remove();
  },
  onDone(ev) {
    $("#ev-run").style.display = ""; $("#ev-stop").style.display = "none";
    setTimeout(() => $("#ev-progress-card").style.display = "none", 800);
    if (ev.result) { this.render(ev.result); UI.toast("📊 Evaluation complete, results saved to results/"); }
    else UI.toast(ev.error ? "❌ " + esc(ev.error) : "Evaluation stopped");
  },

  render(res) {
    const rows = res.rows, best = (k, low) => {
      const vals = rows.map(r => r[k]).filter(v => v !== null && v !== undefined);
      return low ? Math.min(...vals) : Math.max(...vals);
    };
    const bAcc = best("accuracy"), bCons = best("consistency"), bTime = best("seconds", true), bSteps = best("steps", true), bTok = best("tokens", true);
    const cell = (v, b, fmt) => `<td class="${v === b ? "best" : ""}">${fmt(v)}</td>`;
    const pct = v => Math.round(v * 100) + "%";
    const required = UI.meta.required;
    const main = rows.filter(r => required.includes(r.technique));
    const table = `<table class="tbl"><thead><tr><th>Reasoning technique</th><th>Correctness</th><th>Consistency</th><th>Execution time (s / case)</th><th>Reasoning steps</th><th>LLM calls</th><th>Tokens / case</th><th>Under-triage ⚠</th></tr></thead><tbody>
      ${main.map(r => `<tr><td><b>${esc(r.name)}</b></td>${cell(r.accuracy, bAcc, pct)}${cell(r.consistency, bCons, v => v === null ? "n/a" : v.toFixed(2))}
        ${cell(r.seconds, bTime, v => v.toFixed(2))}${cell(r.steps, bSteps, v => v)}<td>${r.calls}</td>${cell(r.tokens, bTok, v => v)}<td>${pct(r.under_triage)}</td></tr>`).join("")}
      </tbody></table>`;
    const fs = ["io", "fewshot_io", "cot", "fewshot_cot"].map(k => rows.find(r => r.technique === k)).filter(Boolean);
    const fsTable = fs.length >= 2 ? `<table class="tbl"><thead><tr><th>Prompting</th><th>Zero-shot</th><th>Few-shot (3 examples)</th><th>Gain</th></tr></thead><tbody>
      ${[["Input–Output", "io", "fewshot_io"], ["Chain of Thought", "cot", "fewshot_cot"]].map(([n, z, f]) => {
        const a = rows.find(r => r.technique === z), b = rows.find(r => r.technique === f);
        return a && b ? `<tr><td><b>${n}</b></td><td>${pct(a.accuracy)}</td><td>${pct(b.accuracy)}</td><td><b style="color:${b.accuracy >= a.accuracy ? "#047857" : "#be123c"}">${b.accuracy >= a.accuracy ? "+" : ""}${Math.round((b.accuracy - a.accuracy) * 100)} pts</b></td></tr>` : "";
      }).join("")}</tbody></table>` : '<p class="muted">Select IO/Few-Shot IO and CoT/Few-Shot CoT to compare zero-shot vs few-shot.</p>';
    const chart = (title, key, fmt, color, low) => {
      const vals = rows.map(r => r[key] ?? 0), max = Math.max(...vals, 0.0001);
      return `<div class="card chart"><h4>${title}${low ? ' <span class="muted">(lower is better)</span>' : ""}</h4>${rows.map(r => `<div class="hbar"><span>${esc(r.name)}</span>
        <div class="track"><div class="fill" data-w="${(r[key] ?? 0) / max * 100}" style="background:${color}"></div></div><b>${r[key] === null ? "n/a" : fmt(r[key])}</b></div>`).join("")}</div>`;
    };
    const heat = `<table class="tbl heat"><thead><tr><th>Technique</th>${res.cases.map(c => `<th title="${esc(c.name)}: ${esc(c.trap)}">${c.id}<br>${esiBadge(c.truth, "sm")}</th>`).join("")}</tr></thead><tbody>
      ${rows.map(r => `<tr><td><b>${esc(r.name)}</b></td>${res.cases.map(c => {
        const m = res.matrix[r.technique][c.id]; const a = m ? m.acc : 0;
        const bg = `hsl(${a * 130},75%,${88 - a * 18}%)`;
        return `<td class="h" style="background:${bg}" title="answers: ${m ? m.answers.join(", ") : ""}">${Math.round(a * 100)}%</td>`;
      }).join("")}</tr>`).join("")}</tbody></table>
      <p class="muted">${res.cases.map(c => `<b>${c.id}</b> ${esc(c.name)} (${esc(c.trap)})`).join(" · ")}</p>`;
    $("#ev-results").innerHTML = `
      <div class="card"><div class="card-head"><h3>📋 Comparison table</h3><span class="muted">${res.cases.length} test cases × ${res.repeats} repeats · brain: ${esc(res.llm || "")} · ${esc(res.created)}</span>
        <span style="margin-left:auto;display:flex;gap:6px"><a class="btn tiny" href="/api/results/csv/${res.stamp}" target="_blank">⬇ CSV</a><a class="btn tiny" href="/api/results/latest.md" target="_blank">⬇ Markdown</a></span></div>
        ${table}<p class="muted">★ = best value. Correctness = share of runs equal to the ground-truth ESI. Consistency = average share of repeats agreeing with the most common answer (1.00 = always identical). Under-triage = patient judged LESS urgent than they are (the dangerous error).</p></div>
      <div class="charts">
        ${chart("✅ Correctness", "accuracy", pct, "linear-gradient(90deg,#10b981,#059669)")}
        ${chart("🎯 Consistency", "consistency", v => v.toFixed(2), "linear-gradient(90deg,#38bdf8,#6366f1)")}
        ${chart("⏱ Execution time (s / case)", "seconds", v => v.toFixed(2), "linear-gradient(90deg,#fbbf24,#f97316)", true)}
        ${chart("🔤 Tokens per case (resource usage)", "tokens", v => v, "linear-gradient(90deg,#f472b6,#db2777)", true)}
      </div>
      <div class="grid2"><div class="card"><h3>📚 Few-shot vs zero-shot</h3>${fsTable}</div>
        <div class="card"><h3>🧾 Evaluation criteria</h3><ul class="interp">
          <li><b>Correctness</b>: predicted ESI = ground-truth ESI (computed by the deterministic ESI v4 rules in <code>knowledge.py</code>).</li>
          <li><b>Consistency</b>: same prompt, repeated runs, so stochastic stability can be measured.</li>
          <li><b>Execution time</b>: seconds per case (modelled response time of each LLM call).</li>
          <li><b>Reasoning steps</b>: CoT lines, samples, tree nodes, ReAct cycles and reflection rounds.</li>
          <li><b>Resource usage</b>: LLM calls and tokens per case.</li></ul></div></div>
      <div class="card"><h3>🗺 Per-case correctness heat-map</h3>${heat}</div>
      <div class="card"><h3>💡 Interpretation</h3><ul class="interp">${res.interpretation.map(s => `<li>${esc(s)}</li>`).join("")}</ul></div>`;
    setTimeout(() => $$("#ev-results .fill").forEach(f => f.style.width = f.dataset.w + "%"), 60);
  },
};
UI.on("init", () => Eval.init());
UI.on("view:eval", () => { Eval.estimate(); Eval.load(); });
UI.on("eval_progress", ev => Eval.onProgress(ev));
UI.on("eval_done", ev => Eval.onDone(ev));
