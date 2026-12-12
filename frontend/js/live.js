/* ===== Live Simulation view ===== */
const POS = {
  "Sentinel": [260, 62], "Triage Agent": [452, 172], "Safety Auditor": [388, 362],
  "Resource Agent": [132, 362], "Coordinator": [68, 172], "Blackboard": [260, 222],
};
const EDGES = [["Sentinel", "Coordinator"], ["Sentinel", "Resource Agent"], ["Coordinator", "Triage Agent"],
  ["Triage Agent", "Safety Auditor"], ["Coordinator", "Resource Agent"], ["Sentinel", "Triage Agent"]];
const ZONE_LABEL = { RESUS: "🚨 Resuscitation", ACUTE: "🩺 Acute care", HALLWAY: "🚪 Hallway (surge)", FAST_TRACK: "⚡ Fast track" };

const Live = {
  status: "idle", speed: 1, filters: new Set(Object.keys(KINDS)), seenChips: new Set(), bedSig: {}, replay: false,

  init() {
    const sel = $("#live-tech");
    sel.innerHTML = Object.entries(TECH_INFO).map(([k, v]) => `<option value="${k}" ${k === "cot" ? "selected" : ""}>${v[0]}</option>`).join("");
    $("#live-speed").oninput = e => {
      this.speed = +e.target.value; $("#live-speed-val").textContent = this.speed + "×";
      if (this.status === "running" || this.status === "paused") API.post("/api/demo/control", { action: "speed", speed: this.speed });
    };
    $("#log-filters").innerHTML = Object.entries(KINDS).map(([k, v]) =>
      `<button class="on" data-k="${k}" style="background:${v.c}">${v.ico} ${k.toLowerCase()}</button>`).join("");
    $$("#log-filters button").forEach(b => b.onclick = () => {
      b.classList.toggle("on"); const k = b.dataset.k;
      this.filters.has(k) ? this.filters.delete(k) : this.filters.add(k);
      $$("#log .ln").forEach(l => l.style.display = this.filters.has(l.dataset.k) ? "" : "none");
    });
    this.buildNet();
    this.buildChecklist();
    this.restore();
  },

  /* ---------------- controls ---------------- */
  async start() {
    this.resetUI();
    await API.post("/api/demo/start", { technique: $("#live-tech").value, speed: this.speed, fresh_memory: $("#live-fresh").checked });
  },
  pauseResume() { API.post("/api/demo/control", { action: this.status === "paused" ? "resume" : "pause" }); },
  step() { API.post("/api/demo/control", { action: "step" }); },
  stop() { API.post("/api/demo/control", { action: "stop" }); },
  setStatus(s) {
    this.status = s;
    const running = ["running", "paused", "stepping"].includes(s);
    $("#btn-pause").disabled = !running; $("#btn-step").disabled = !running; $("#btn-stop").disabled = !running;
    $("#btn-pause").innerHTML = s === "paused" || s === "stepping" ? "▶ Resume" : "⏸ Pause";
    $("#btn-start").innerHTML = running ? "↻ Restart" : (s === "finished" || s === "stopped" ? "↻ Run again" : "▶ Start shift");
    $("#nav-live-dot").classList.toggle("on", s === "running");
  },

  resetUI() {
    $("#log").innerHTML = ""; $("#msg-ticker").innerHTML = ""; this.seenChips.clear(); this.bedSig = {};
    $("#live-reasoning").innerHTML = '<div class="empty">No reasoning yet.</div>';
    $$(".req").forEach(r => r.classList.remove("done")); this.updateReqCount();
    $("#floor").innerHTML = "";
  },

  async restore() {
    const d = await API.get("/api/demo/state");
    if (!d.state) return;
    this.replay = true;
    this.renderState(d.state);
    d.history.forEach(ev => { if (["log", "message", "requirement"].includes(ev.type)) UI.emit(ev); });
    const lastR = [...d.history].reverse().find(e => e.type === "reasoning");
    if (lastR) this.onReasoning(lastR);
    this.replay = false;
    this.setStatus(d.state.status);
  },

  /* ---------------- network ---------------- */
  buildNet() {
    const svg = $("#net");
    let h = `<defs><filter id="glow"><feGaussianBlur stdDeviation="3" result="b"/><feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter></defs>`;
    Object.keys(AGENTS).forEach(a => {
      const [x, y] = POS[a], [bx, by] = POS["Blackboard"];
      h += `<line x1="${x}" y1="${y}" x2="${bx}" y2="${by}" stroke="#d1fae5" stroke-width="1.5" stroke-dasharray="4 5"/>`;
    });
    EDGES.forEach(([a, b]) => {
      const [x1, y1] = POS[a], [x2, y2] = POS[b];
      h += `<line class="net-edge" id="${this.eid(a, b)}" x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}"/>`;
    });
    const [bx, by] = POS["Blackboard"];
    h += `<g class="bb" id="bb"><rect x="${bx - 62}" y="${by - 28}" width="124" height="56" rx="12"/>
      <text x="${bx}" y="${by - 4}" text-anchor="middle" font-size="18">📋</text>
      <text x="${bx}" y="${by + 16}" text-anchor="middle" font-size="11.5" font-weight="700" fill="#047857">Blackboard</text></g>`;
    Object.entries(AGENTS).forEach(([n, a]) => {
      const [x, y] = POS[n];
      h += `<g class="node" id="node-${n.replace(/ /g, "_")}">
        <circle class="node-pulse" cx="${x}" cy="${y}" r="34" stroke="${a.color}"/>
        <circle class="node-ring" cx="${x}" cy="${y}" r="32" stroke="${a.color}"/>
        <text class="ico" x="${x}" y="${y + 1}">${a.ico}</text>
        <text class="lbl" x="${x}" y="${y + 50}">${n}</text>
        <text class="st" x="${x}" y="${y + 64}">idle</text></g>`;
    });
    h += `<g id="fx"></g>`;
    svg.innerHTML = h;
  },
  eid(a, b) { return "e-" + [a, b].sort().join("-").replace(/ /g, "_"); },
  node(n) { return $("#node-" + n.replace(/ /g, "_")); },
  setAgent(n, status) {
    const g = this.node(n); if (!g) return;
    g.classList.toggle("active", status !== "idle");
    $(".st", g).textContent = status;
  },
  fly(from, to, color, delay = 0) {
    if (this.replay) return;
    const p1 = POS[from], p2 = POS[to] || POS["Blackboard"]; if (!p1 || !p2) return;
    const fx = $("#fx");
    const c = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    c.setAttribute("r", 7); c.setAttribute("fill", color); c.setAttribute("filter", "url(#glow)");
    c.setAttribute("cx", p1[0]); c.setAttribute("cy", p1[1]);
    fx.appendChild(c);
    const edge = $("#" + this.eid(from, to));
    const dur = Math.max(250, 750 / this.speed); let t0 = null;
    const tick = ts => {
      if (t0 === null) t0 = ts + delay;
      const k = Math.min(1, Math.max(0, (ts - t0) / dur)), e = k < .5 ? 2 * k * k : 1 - Math.pow(-2 * k + 2, 2) / 2;
      c.setAttribute("cx", p1[0] + (p2[0] - p1[0]) * e); c.setAttribute("cy", p1[1] + (p2[1] - p1[1]) * e);
      if (edge && k > 0) { edge.classList.add("hot"); edge.style.stroke = color; }
      if (k < 1) requestAnimationFrame(tick);
      else {
        c.remove();
        if (edge) setTimeout(() => { edge.classList.remove("hot"); edge.style.stroke = ""; }, 150);
        if (to === "Blackboard") { $("#bb").classList.remove("flash"); void $("#bb").offsetWidth; $("#bb").classList.add("flash"); }
      }
    };
    requestAnimationFrame(tick);
  },
  ripple(from) {
    if (this.replay) return;
    const [x, y] = POS[from];
    const r = document.createElementNS("http://www.w3.org/2000/svg", "circle");
    r.setAttribute("cx", x); r.setAttribute("cy", y); r.setAttribute("class", "ripple");
    $("#fx").appendChild(r);
    r.animate([{ r: 30, opacity: .9 }, { r: 120, opacity: 0 }], { duration: 900 / this.speed, easing: "ease-out" }).onfinish = () => r.remove();
  },
  onMessage(ev) {
    const m = MECH[ev.mechanism] || MECH.direct;
    if (ev.mechanism === "broadcast") {
      this.ripple(ev.sender);
      ev.recipients.forEach((r, i) => this.fly(ev.sender, r, m.hex, i * 80));
    } else this.fly(ev.sender, ev.recipient, m.hex);
    const t = $("#msg-ticker");
    t.insertAdjacentHTML("afterbegin", `<div><i style="background:${m.hex}">${m.label}</i><b>${esc(ev.sender)}</b> → <b>${esc(ev.mechanism === "broadcast" ? ev.recipients.join(", ") : ev.recipient)}</b>: ${esc(ev.summary)}</div>`);
    while (t.children.length > 3) t.lastChild.remove();
    this.addLog({ tick: ev.tick, kind: "MESSAGE", agent: m.label, text: `${ev.sender} → ${ev.mechanism === "broadcast" ? "[" + ev.recipients.join(", ") + "]" : ev.recipient} · ${ev.topic} · ${ev.summary}` });
    if (ev.topic === "alert.deterioration") setTimeout(() => $$(`[data-pid="${ev.summary.split(" ")[1]}"]`).forEach(c => c.classList.add("alarm")), 300);
  },

  /* ---------------- checklist ---------------- */
  buildChecklist() {
    $("#req-list").innerHTML = REQUIREMENTS.map(([k, t, d]) => `<div class="req" id="req-${k}" title="${esc(d)}"><i>✓</i>${t}</div>`).join("");
    this.updateReqCount();
  },
  markReq(k) { const r = $("#req-" + k); if (r && !r.classList.contains("done")) { r.classList.add("done"); this.updateReqCount(); } },
  updateReqCount() { $("#req-count").textContent = `${$$(".req.done").length} / ${REQUIREMENTS.length} demonstrated`; },

  /* ---------------- log + narrator ---------------- */
  addLog(ev) {
    const k = KINDS[ev.kind] || KINDS.SYSTEM;
    const log = $("#log");
    const near = log.scrollHeight - log.scrollTop - log.clientHeight < 60;
    log.insertAdjacentHTML("beforeend", `<div class="ln" data-k="${ev.kind}" style="${this.filters.has(ev.kind) ? "" : "display:none"}">
      <span class="t">t${ev.tick ?? "-"}</span><span class="k" style="color:${k.c}">${k.ico} ${ev.kind}</span>
      <span class="a">${esc(ev.agent)}</span><span class="x">${esc(ev.text)}</span></div>`);
    while (log.children.length > 900) log.firstChild.remove();
    if (near) log.scrollTop = log.scrollHeight;
  },
  narrate(ev) {
    if (this.replay || ev.kind === "LOOP" && !/Tick|STOPPED/.test(ev.text)) return;
    const k = KINDS[ev.kind] || KINDS.SYSTEM, n = $("#narrator");
    const agent = AGENTS[ev.agent] ? AGENTS[ev.agent].ico + " " : "";
    $(".n-icon", n).textContent = k.ico;
    $(".n-text", n).innerHTML = `<b>${agent}${esc(ev.agent)}</b> · <span style="opacity:.75">${ev.kind.toLowerCase()}</span><br>${esc(ev.text).slice(0, 260)}`;
    if (["ADAPTATION", "MEMORY", "REFLECTION"].includes(ev.kind)) { n.classList.remove("flash"); void n.offsetWidth; n.classList.add("flash"); }
  },

  /* ---------------- floor ---------------- */
  renderState(s) {
    if (!s) return;
    $("#st-tick").textContent = s.tick;
    const st = $("#st-strategy"); st.textContent = s.strategy; st.classList.toggle("surge", s.strategy === "SURGE");
    $("#st-occ").textContent = Math.round(s.env.occupancy * 100) + "%";
    $("#st-msgs").textContent = Object.values(s.messages || {}).reduce((a, b) => a + b, 0);
    $("#st-calls").textContent = s.usage.calls;
    $("#floor-sub").textContent = `tick ${s.tick} · ${s.technique_name} · ${s.llm}` + (s.budget && s.budget.max ? ` · Gemini requests ${Math.min(s.budget.used, s.budget.max)}/${s.budget.max}` : "")
      + (s.fallbacks ? ` · ${s.fallbacks} call(s) answered offline` : "");
    this.renderFloor(s.env);
  },
  chip(p, loc) {
    const key = p.id + "|" + loc + "|" + p.esi;
    const fresh = !this.seenChips.has(key); this.seenChips.add(key);
    return `<div class="pt ${p.existing ? "old" : ""}" data-pid="${p.id}" style="${fresh && !this.replay ? "" : "animation:none"}">
      ${p.esi ? `<span class="esi e${p.esi}">${p.esi}</span>` : '<span class="esi e0">?</span>'}
      <div><div class="pn">${esc(p.id)} ${p.existing ? "" : esc(p.name)}</div><div class="pc">${esc(p.complaint)}</div></div></div>`;
  },
  renderFloor(env) {
    const floor = $("#floor");
    if (!floor.children.length) {
      floor.innerHTML = ["RESUS", "ACUTE", "HALLWAY", "FAST_TRACK"].map(z => `<div class="zone ${z}" id="zone-${z}">
          <h5>${ZONE_LABEL[z]}<small id="zc-${z}"></small></h5><div class="beds">${env.beds.filter(b => b.zone === z).map(b =>
        `<div class="bed" id="bed-${b.id}"><div class="bid">${b.id}</div><div class="bc"></div></div>`).join("")}</div></div>`).join("")
        + `<div class="zone WAITING"><h5>🪑 Waiting room<small id="zc-WAITING"></small></h5><div class="wait-list" id="wait-list"></div></div>
           <div class="zone OUT"><h5>🚑 Left the department</h5><div class="out-list" id="out-list"></div></div>`;
    }
    const hall = $("#zone-HALLWAY");
    if (env.hallway_open && hall.classList.contains("locked")) hall.classList.add("opened");
    hall.classList.toggle("locked", !env.hallway_open);
    $("#zc-HALLWAY").textContent = env.hallway_open ? "OPEN" : "🔒 closed";
    ["RESUS", "ACUTE", "FAST_TRACK"].forEach(z => {
      const bs = env.beds.filter(b => b.zone === z); $("#zc-" + z).textContent = `${bs.filter(b => b.occupant).length}/${bs.length}`;
    });
    env.beds.forEach(b => {
      const p = b.occupant ? env.patients[b.occupant] : null;
      const sig = p ? p.id + "|" + p.esi : "";
      if (this.bedSig[b.id] === sig) return;
      const prev = this.bedSig[b.id]; this.bedSig[b.id] = sig;
      const el = $("#bed-" + b.id);
      el.classList.toggle("occ", !!p);
      $(".bc", el).innerHTML = p ? this.chip(p, b.id) : "";
      if (p && prev !== undefined && !this.replay) { el.classList.remove("moved"); void el.offsetWidth; el.classList.add("moved"); }
    });
    const waiting = env.waiting.map(id => env.patients[id]);
    $("#zc-WAITING").textContent = waiting.length ? `${waiting.length} waiting` : "empty";
    $("#wait-list").innerHTML = waiting.length ? waiting.map(p => this.chip(p, "W")).join("") : '<span class="muted">nobody is waiting</span>';
    const out = Object.values(env.patients).filter(p => ["ICU", "HOME"].includes(p.location));
    $("#out-list").innerHTML = out.map(p => `<span>${p.location === "ICU" ? "🏥 ICU" : "🏠 home"} · ${esc(p.id)}</span>`).join("") || '<span class="muted" style="border:none">nobody yet</span>';
  },

  onReasoning(ev) {
    $("#live-reason-sub").innerHTML = `${esc(ev.patient_id)} ${esc(ev.name)}`;
    Render.trace($("#live-reasoning"), ev.result, { compact: true, delay: this.replay ? 0 : 110 / this.speed });
  },
};

UI.on("init", () => Live.init());
UI.on("demo_reset", ev => { Live.resetUI(); Live.renderState(ev.state); });
UI.on("state", ev => Live.renderState(ev.state));
UI.on("log", ev => { Live.addLog(ev); Live.narrate(ev); });
UI.on("message", ev => Live.onMessage(ev));
UI.on("requirement", ev => Live.markReq(ev.key));
UI.on("agent", ev => Live.setAgent(ev.agent, ev.status));
UI.on("reasoning", ev => Live.onReasoning(ev));
UI.on("tick", ev => { $("#st-tick").textContent = ev.tick; });
UI.on("demo_status", ev => {
  Live.setStatus(ev.status);
  if (ev.status === "finished") UI.toast("✅ Shift finished: " + esc(ev.stop_reason), 6000);
});
UI.on("reflection", ev => {
  if (Live.replay) return;
  $("#live-reasoning .trace").insertAdjacentHTML("beforeend", `<div class="reflect-flow"><span>Draft</span>${esiBadge(ev.before)}
    <span class="big">➜ 🛡 Safety Auditor critique ➜ ✏ revise ➜</span>${esiBadge(ev.after)}<span>Revised</span></div>`);
});
