# Assignment 3: Submission guide (MediTriage-MAS)

**Project:** a multi-agent system for Emergency Department triage and bed coordination.
**Brain:** Google Gemini 3.5 Flash-Lite. **Language:** Python 3.10+ (standard library only, nothing to install).

## How to run (2 steps)

1. Install Python 3.10 or newer (python.org) if it is not already installed.
2. Double-click **`start.bat`** (or run `python run.py`). The GUI opens at **http://localhost:8000**.

An internet connection is required for Gemini.

## Where each deliverable is

| Required deliverable (Section 6) | File / location |
|---|---|
| Executable source code with all agent components | `backend/` (Python) + `frontend/` (GUI) + `run.py` |
| System architecture diagram | `docs/architecture.svg` (also on the GUI's **Architecture** page) |
| Brief technical report | `docs/Technical_Report.pdf` (HTML version: `docs/Technical_Report.html`) |
| Execution logs (communication, observation, adaptation, memory, reflection) | `docs/execution_logs/shift1_empty_memory.log`, `shift2_with_episodic_memory.log` (+ `logs/*.jsonl`) |
| Screenshots | `docs/screenshots/` |
| Comparison tables with interpretation | `docs/execution_logs/comparison_results.md`, `results/*.csv` (also on the GUI's **Evaluation** page) |
| Live demonstration | GUI → **Live Simulation** → *Start shift* |

## Where each implementation requirement is (Section 3)

| # | Component | Code |
|---|---|---|
| 1 | Agent communication (4 mechanisms) | `backend/communication.py` |
| 2 | Observation | `backend/agents.py` → `Sentinel.observe` |
| 3 | Adaptation | `backend/agents.py` → `ResourceAgent.set_strategy`, re-triage in `TriageAgent` |
| 4 | Reasoning loops + stopping conditions | `backend/runtime.py`, loops in `reasoning.py` / `agents.py` |
| 5 | Input–Output | `backend/reasoning.py` → `run_io` |
| 6 | Chain of Thought | `run_cot` |
| 7 | Few-Shot (vs zero-shot) | `run_io` / `run_cot` with `few_shot=True` |
| 8 | CoT + Self-Consistency | `run_self_consistency` |
| 9 | Tree of Thought | `run_tot` |
| 10 | ReAct | `run_react` + `backend/tools.py` |
| 11 | Memory (short-term + episodic) | `backend/memory.py` |
| 12 | Reflection | `critique_once`, `revise_once`, `SafetyAuditor` |
| 13 | Comparative evaluation | `backend/evaluation.py` |

## Suggested live-demo order (about 5 minutes)

1. **Architecture** page: the 5 agents and the 4 communication mechanisms.
2. **Live Simulation**: press *Start shift*. The requirement checklist lights up as each component is demonstrated.
3. **Reasoning Lab**: patient T2 → *Compare all 7*, then show Tree of Thought and ReAct + Reflection.
4. **Memory** page: episodic lessons and the vector-search test.
5. **Evaluation** page: comparison table, charts and interpretation.

Note: the Gemini API key is in `config.local.json` (included in this submission so the program runs immediately).
