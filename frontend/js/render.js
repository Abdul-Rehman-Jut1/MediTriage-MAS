/* ===== shared renderer for reasoning traces (Lab + Live) ===== */
const STEP_STYLE = {
  prompt: ["📝", "#64748b"], thought: ["💭", "#7c3aed"], answer: ["🎯", "#059669"], action: ["⚙", "#4f46e5"],
  observation: ["👁", "#0d9488"], stop: ["⏹", "#475569"], critique: ["🛡", "#dc2626"], revision: ["✏", "#ea580c"],
  vote: ["🗳", "#0ea5e9"], branch: ["🌿", "#16a34a"],
};
const ESI_HEX = { 1: "#e11d48", 2: "#f97316", 3: "#eab308", 4: "#16a34a", 5: "#0ea5e9" };

const Render = {
  header(r) {
    const verdict = r.ground_truth ? `<span class="verdict ${r.correct ? "ok" : "bad"}">${r.correct ? "✔ correct" : "✘ wrong"}</span>` : "";
    return `<div class="tr-head">
      <b style="font-size:15px">${esc(r.technique_name)}</b> → ${esiBadge(r.esi)}
      ${r.ground_truth ? `<span class="muted">ground truth</span> ${esiBadge(r.ground_truth)}` : ""} ${verdict}
    </div>
    <div class="chips">
      <span class="chip">🔁 <b>${r.reasoning_steps}</b> reasoning steps</span>
      <span class="chip">📞 <b>${r.usage.calls}</b> LLM calls</span>
      <span class="chip">🔤 <b>${r.usage.tokens}</b> tokens</span>
      <span class="chip">⏱ <b>${r.seconds.toFixed(2)}</b> s</span>
    </div>`;
  },

  step(s, i, delay) {
    const [ico, c] = STEP_STYLE[s.type] || ["•", "#94a3b8"];
    let title = esc(s.title);
    if (s.type === "critique") {
      const ok = /APPROVE/.test(s.title);
      return this._box(ok ? "✅" : "🛡", ok ? "#16a34a" : "#dc2626", title + (s.esi ? " " + esiBadge(s.esi, "sm") : ""), esc(s.text), i, delay);
    }
    if (s.esi && ["answer", "revision"].includes(s.type)) title += " " + esiBadge(s.esi, "sm");
    const cls = s.type === "prompt" ? "prompt" : "";
    if (s.type === "prompt") title += ' <span class="muted">(click to show the prompt)</span>';
    return this._box(ico, c, title, esc(s.text), i, delay, cls);
  },
  _box(ico, c, title, text, i, delay, cls = "") {
    return `<div class="st ${cls}" style="--c:${c};animation-delay:${i * delay}ms" ${cls === "prompt" ? 'onclick="this.classList.toggle(\'open\')"' : ""}>
      <div class="sb" style="background:${c}">${ico}</div>
      <div class="sc"><div class="stt">${title}</div><div class="stx">${text}</div></div></div>`;
  },

  samples(r, delay) {
    const ss = r.extra.samples || [];
    return `<div class="samples">${ss.map((s, i) => `<div class="sample" style="animation-delay:${i * delay * 2}ms">
      <div class="sh"><span>Sample ${s.i}</span>${esiBadge(s.esi, "sm")}</div>
      <div class="muted">${esc(s.chain.slice(-2).join(" · ")).slice(0, 150)}</div></div>`).join("")}</div>`;
  },
  votes(step, delayMs) {
    const v = step.votes || {}; const max = Math.max(1, ...Object.values(v));
    const html = `<div class="votes" data-anim="1">${[1, 2, 3, 4, 5].map(e => `<div class="vote">
      <small>${v[e] || 0}</small><div class="bar" data-h="${((v[e] || 0) / max) * 80}" style="background:${ESI_HEX[e]}"></div>
      <span class="esi e${e} sm">${e}</span></div>`).join("")}</div>
      <div class="muted" style="text-align:center">${esc(step.text)} → winner ${esiBadge(step.esi, "sm")}</div>`;
    setTimeout(() => $$(".votes[data-anim] .bar").forEach(b => b.style.height = b.dataset.h + "px"), delayMs);
    return html;
  },

  tree(nodes, delay) {
    const W = 660, H = 300, byDepth = [[], [], []];
    nodes.forEach(n => byDepth[n.depth].push(n));
    const pos = {};
    byDepth[0].forEach(n => pos[n.id] = [W / 2, 40]);
    byDepth[1].forEach((n, i) => pos[n.id] = [(W / (byDepth[1].length + 1)) * (i + 1), 145]);
    byDepth[2].forEach(n => { const p = pos[n.parent]; pos[n.id] = [p[0], 250]; });
    let edges = "", boxes = "";
    nodes.forEach((n, k) => {
      const [x, y] = pos[n.id];
      if (n.parent) {
        const [px, py] = pos[n.parent];
        const sel = n.status === "selected" ? "sel" : "";
        edges += `<path class="${sel}" d="M${px} ${py + 24} C ${px} ${(py + y) / 2}, ${x} ${(py + y) / 2}, ${x} ${y - 26}"/>`;
      }
      const col = n.esi ? ESI_HEX[n.esi] : "#0f172a";
      const w = n.depth === 0 ? 260 : 120;
      const label = n.depth === 0 ? esc(n.label).slice(0, 38) : `ESI ${n.esi}`;
      const sub = n.depth === 0 ? "problem" : (n.status === "pruned" ? `✂ pruned · ${n.score}/10` : `score ${n.score}/10`);
      boxes += `<g class="tn ${n.status}" style="animation-delay:${k * delay * 1.5}ms">
        <rect x="${x - w / 2}" y="${y - 24}" width="${w}" height="50" fill="${n.depth ? col + "22" : "#f1f5f9"}" stroke="${col}"/>
        <text x="${x}" y="${y - 3}" font-weight="800" fill="${n.depth ? col : "#0f172a"}">${label}</text>
        <text x="${x}" y="${y + 15}" fill="#475569" font-size="11">${sub}${n.status === "selected" && n.depth === 2 ? " ★" : ""}</text></g>`;
    });
    return `<div class="tree"><svg viewBox="0 0 ${W} ${H}">
      <text x="8" y="40" fill="#94a3b8" font-size="11">depth 0</text><text x="8" y="145" fill="#94a3b8" font-size="11">depth 1: generate + evaluate</text>
      <text x="8" y="250" fill="#94a3b8" font-size="11">depth 2: expand + re-evaluate</text>${edges}${boxes}</svg></div>`;
  },

  trace(el, r, { delay = 140, compact = false } = {}) {
    let html = this.header(r);
    let i = 0;
    const steps = r.steps;
    if (r.technique === "self_consistency") {
      steps.filter(s => s.type === "prompt").forEach(s => html += this.step(s, i++, delay));
      html += this.samples(r, delay);
      const v = steps.find(s => s.type === "vote");
      if (v) html += this.votes(v, 200 + (r.extra.samples || []).length * delay * 2);
    } else if (r.technique === "tot") {
      const t = steps.find(s => s.type === "tree");
      html += `<div class="muted">${esc(t.text)}</div>` + this.tree(t.nodes, delay);
      if (!compact) steps.filter(s => s.type === "branch").forEach(s => html += this.step(s, i++, delay / 2));
      steps.filter(s => s.type === "answer").forEach(s => html += this.step(s, i++, delay));
    } else {
      steps.forEach(s => { if (!(compact && s.type === "prompt")) html += this.step(s, i++, delay); });
    }
    const ref = r.extra && r.extra.reflection;
    if (ref) {
      html += `<div class="reflect-flow"><span>Draft</span>${esiBadge(ref.initial_esi)}<span class="big">${ref.changed ? "➜ 🛡 critique ➜ ✏ revise ➜" : "➜ 🛡 approved ➜"}</span>${esiBadge(ref.final_esi)}<span>Final</span></div>`;
    }
    el.innerHTML = `<div class="trace ${compact ? "compact" : ""}">${html}</div>`;
  },
};
