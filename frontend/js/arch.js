/* ===== Architecture view ===== */
const REQ_MAP = [
  ["1", "Agent communication", "backend/communication.py", "MessageBus.send (direct), .broadcast (pub/sub), .request (request–response), Blackboard (shared state)"],
  ["2", "Observation", "backend/agents.py → Sentinel.observe", "Perceives arrivals, vitals and discharges, updates beliefs + STM, broadcasts"],
  ["3", "Adaptation", "agents.py → ResourceAgent.set_strategy / TriageAgent re-triage", "STANDARD → SURGE after feedback or high occupancy; re-triage on deterioration"],
  ["4", "Reasoning & loops", "backend/runtime.py → MASRuntime.run", "Tick loop with 3 stopping conditions; reflection, ReAct, SC and planner loops each have explicit limits"],
  ["5", "Input–Output", "backend/reasoning.py → run_io", "Direct prompt 'Reply ONLY with ESI: n'"],
  ["6", "Chain of Thought", "reasoning.py → run_cot", "Decision points A–D, each step logged"],
  ["7", "Few-Shot", "reasoning.py → run_io/run_cot(few_shot=True)", "3 worked examples in knowledge.FEW_SHOT_EXAMPLES; compared with zero-shot in Evaluation"],
  ["8", "CoT + Self-Consistency", "reasoning.py → run_self_consistency", "Up to 5 samples at T=0.9, majority vote, ties → more urgent, early stop on majority"],
  ["9", "Tree of Thought", "reasoning.py → run_tot", "3 branches → evaluator scores → beam 2 → expand/verify → best leaf"],
  ["10", "ReAct", "reasoning.py → run_react + tools.py", "Thought / Action / Observation, 5 tools, max 6 cycles, loop guard"],
  ["11", "Memory", "backend/memory.py", "ShortTermMemory (sliding window), EpisodicMemory (persistent + vector retrieval)"],
  ["12", "Reflection", "reasoning.py → critique_once / revise_once; agents.py → SafetyAuditor", "Checklist + LLM critique → revise → lesson stored"],
  ["13", "Comparative evaluation", "backend/evaluation.py", "Correctness, consistency, time, steps, calls, tokens over 10 cases × repeats"],
];
const Arch = {
  loaded: false,
  async load() {
    if (this.loaded) return;
    $("#arch-svg").innerHTML = await (await fetch("/docs/architecture.svg")).text();
    $("#req-table").innerHTML = `<thead><tr><th>#</th><th>Component</th><th>Implemented in</th><th>How it works / is shown</th></tr></thead><tbody>${REQ_MAP.map(r =>
      `<tr><td>${r[0]}</td><td><b>${r[1]}</b></td><td><code>${r[2]}</code></td><td>${r[3]}</td></tr>`).join("")}</tbody>`;
    this.loaded = true;
  },
};
UI.on("view:arch", () => Arch.load());
