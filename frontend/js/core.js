/* ===== core: API, live event stream, navigation, shared constants ===== */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const sleep = ms => new Promise(r => setTimeout(r, ms));
const esiBadge = (e, cls = "") => `<span class="esi e${e || 0} ${cls}">${e ? "ESI " + e : "?"}</span>`;

const API = {
  async get(u) { const r = await fetch(u); return r.json(); },
  async post(u, body = {}) {
    const r = await fetch(u, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    return r.json();
  },
};

const AGENTS = {
  "Sentinel": { ico: "👁️", color: "#0d9488", role: "Monitor · Observation",
    desc: "Scans the department every tick (arrivals, vital signs, free beds). Compares vitals with its short-term memory to spot deterioration and broadcasts alerts." },
  "Coordinator": { ico: "🧭", color: "#2563eb", role: "Orchestrator · Loop control",
    desc: "Runs the main decision loop. It prioritises the work-list, requests triage and beds, sends feedback, and decides when the loop stops." },
  "Triage Agent": { ico: "🧠", color: "#7c3aed", role: "LLM reasoner",
    desc: "Assigns the ESI level with IO, CoT, Few-Shot, Self-Consistency, ToT or ReAct. Uses short-term and episodic memory and revises its answer after critique." },
  "Safety Auditor": { ico: "🛡️", color: "#dc2626", role: "Critic · Reflection",
    desc: "Checks each triage decision against a protocol safety checklist, then answers APPROVE or REVISE with feedback." },
  "Resource Agent": { ico: "🛏️", color: "#ea580c", role: "Planner · Adaptation",
    desc: "Finds beds with a ReAct planning loop. Switches strategy between STANDARD and SURGE based on observations, feedback and memory." },
};

const KINDS = {
  OBSERVATION: { ico: "👁", c: "var(--k-obs)" }, REASONING: { ico: "🧠", c: "var(--k-reason)" },
  ACTION: { ico: "⚙", c: "var(--k-action)" }, ADAPTATION: { ico: "🔄", c: "var(--k-adapt)" },
  MEMORY: { ico: "💾", c: "var(--k-mem)" }, REFLECTION: { ico: "🪞", c: "var(--k-refl)" },
  LOOP: { ico: "🔁", c: "var(--k-loop)" }, SYSTEM: { ico: "⭐", c: "var(--k-sys)" }, MESSAGE: { ico: "✉", c: "var(--k-msg)" },
};
const MECH = {
  "direct": { c: "var(--m-direct)", hex: "#2563eb", label: "DIRECT" },
  "broadcast": { c: "var(--m-broadcast)", hex: "#f59e0b", label: "BROADCAST" },
  "request-response": { c: "var(--m-request)", hex: "#8b5cf6", label: "REQ/RESP" },
  "shared-state": { c: "var(--m-shared)", hex: "#10b981", label: "SHARED" },
};

const REQUIREMENTS = [
  ["comm_direct", "Direct messaging", "Coordinator sends point-to-point feedback to the Resource Agent"],
  ["comm_broadcast", "Broadcast (pub/sub)", "Sentinel publishes arrivals, alerts and ED status to all subscribers"],
  ["comm_request", "Request–Response", "Coordinator ↔ Triage, Triage ↔ Auditor, Coordinator ↔ Resource"],
  ["comm_shared", "Shared state", "Blackboard with the ED status, triage levels and bed locations"],
  ["observation", "Observation", "Sentinel observes the environment and updates its internal state"],
  ["loops", "Decision loop + stop rule", "Tick loop, reflection loop, ReAct loop, each with explicit stopping conditions"],
  ["reasoning", "LLM reasoning", "IO / CoT / Few-Shot / Self-Consistency / ToT / ReAct"],
  ["react", "ReAct cycle", "Reason → Act → Observe with tools and a termination rule"],
  ["reflection", "Reflection", "Safety Auditor critiques, Triage Agent revises"],
  ["improved_after_feedback", "Improved after feedback", "A wrong first decision is corrected"],
  ["adaptation", "Adaptation", "STANDARD → SURGE strategy, re-triage on deterioration"],
  ["memory_stm", "Short-term memory used", "Vital-sign trend from working memory changes the decision"],
  ["memory_store", "Episode stored", "A lesson is written to persistent episodic memory"],
  ["memory_episodic", "Episodic memory used", "A past lesson changes a later decision"],
];

const TECH_INFO = {
  io: ["Input–Output", "Baseline: ask directly for the answer. No reasoning, zero-shot."],
  fewshot_io: ["Few-Shot IO", "Direct answer, but 3 solved examples are shown first."],
  cot: ["Chain of Thought", "Think step by step through ESI decision points A → D."],
  fewshot_cot: ["Few-Shot CoT", "Step-by-step reasoning plus 3 worked examples."],
  self_consistency: ["CoT + Self-Consistency", "Up to 5 independent CoT samples, then a majority vote."],
  tot: ["Tree of Thought", "Generate 3 alternatives, score them, prune, expand, select."],
  react: ["ReAct", "Reason → Act (use a tool) → Observe, repeated until the final answer."],
  react_reflection: ["ReAct + Reflection", "ReAct, then the auditor critiques and the agent revises."],
};

const UI = {
  meta: null, config: null, handlers: {},
  on(type, fn) { (this.handlers[type] ||= []).push(fn); },
  emit(ev) { (this.handlers[ev.type] || []).forEach(fn => { try { fn(ev); } catch (e) { console.error(e); } }); },
  go(view) {
    $$("#nav a").forEach(a => a.classList.toggle("active", a.dataset.view === view));
    $$(".view").forEach(v => v.classList.toggle("active", v.id === "view-" + view));
    location.hash = view;
    (this.handlers["view:" + view] || []).forEach(fn => fn());
    window.scrollTo(0, 0);
  },
  toast(msg, ms = 3000) {
    const d = document.createElement("div"); d.innerHTML = msg; $("#toast").appendChild(d);
    setTimeout(() => d.remove(), ms);
  },
  connect() {
    const es = new EventSource("/api/stream");
    es.onopen = () => { $("#conn").classList.add("ok"); $("#conn span").textContent = "live connection"; };
    es.onerror = () => { $("#conn").classList.remove("ok"); $("#conn span").textContent = "reconnecting…"; };
    es.onmessage = m => { try { this.emit(JSON.parse(m.data)); } catch (e) { console.error(e); } };
  },
  async refreshConfig() {
    this.config = await API.get("/api/config");
    $("#brain-pill span").textContent = this.config.describe;
  },
  async init() {
    $$("#nav a").forEach(a => a.onclick = () => this.go(a.dataset.view));
    $("#brain-pill").onclick = () => this.go("settings");
    this.meta = await API.get("/api/meta");
    await this.refreshConfig();
    this.connect();
    (this.handlers["init"] || []).forEach(fn => fn());
    renderOverview();
    const v = location.hash.slice(1);
    if (v && $("#view-" + v)) this.go(v);
    window.addEventListener("hashchange", () => {
      const h = location.hash.slice(1);
      if (h && $("#view-" + h) && !$("#view-" + h).classList.contains("active")) this.go(h);
    });
  },
};

function renderOverview() {
  $("#agent-cards").innerHTML = Object.entries(AGENTS).map(([n, a]) => `
    <div class="agent-card" style="--c:${a.color}">
      <div class="ac-ico">${a.ico}</div><h4>${n}</h4><div class="ac-role">${a.role}</div><p>${a.desc}</p>
    </div>`).join("");
  const names = { 1: "Resuscitation: immediate life-saving care", 2: "Emergent: high risk, see within 10 min",
    3: "Urgent: stable, needs 2+ resources", 4: "Less urgent: needs 1 resource", 5: "Non-urgent: needs no resources" };
  $("#esi-legend").innerHTML = [1, 2, 3, 4, 5].map(e => `<div>${esiBadge(e)} ${names[e]}</div>`).join("");
  const comps = [
    ["🤝", "Agent communication", "Direct, broadcast, request–response and a shared blackboard"],
    ["👁", "Observation", "Sentinel perceives arrivals, vitals and beds, then updates its beliefs"],
    ["🔄", "Adaptation", "Re-triage on deterioration; STANDARD ↔ SURGE bed strategy"],
    ["🔁", "Reasoning loops", "Tick loop, ReAct loop, reflection loop, self-consistency loop, all with stop rules"],
    ["➡", "Input–Output", "Direct prompting baseline"], ["🪜", "Chain of Thought", "Decision points A–D, logged step by step"],
    ["📚", "Few-Shot", "3 worked examples, compared with zero-shot"], ["🗳", "Self-Consistency", "5 samples, majority vote, early stop"],
    ["🌳", "Tree of Thought", "Generate, evaluate, prune, expand, select"], ["⚙", "ReAct", "5 tools, termination rule, loop guard"],
    ["💾", "Memory", "Sliding-window STM and persistent episodic memory with a vector index"], ["🪞", "Reflection", "Auditor critique → revision → lesson stored"],
    ["📊", "Comparative evaluation", "Correctness, consistency, time, steps, tokens"],
  ];
  $("#req-grid-overview").innerHTML = comps.map(c => `<div><span style="font-size:18px">${c[0]}</span><span><b>${c[1]}</b>${c[2]}</span></div>`).join("");
}

document.addEventListener("DOMContentLoaded", () => UI.init());
