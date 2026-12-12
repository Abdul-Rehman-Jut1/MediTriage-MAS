# MediTriage-MAS: Multi-Agent Emergency Department Triage

Agent-Based Modeling, Assignment 3 (University of Central Punjab).

Five LLM-powered agents run a simulated Emergency Department. They **observe** the department, **communicate** with four
mechanisms, **reason** with six prompting techniques, **act** with tools, **remember** (short-term and episodic memory),
**reflect** on their decisions and **adapt** their strategy.

## Run it (no installation needed)

Requirements: Python 3.10 or newer. Only the standard library is used.

```
python run.py
```

The GUI opens at **http://localhost:8000**. Other options:

| Command | What it does |
|---|---|
| `python run.py --port 8080` | use another port |
| `python run.py --demo` | run two demo shifts in the terminal and write `logs/` |
| `python run.py --evaluate` | run the comparative evaluation in the terminal and write `results/` |

On Windows you can also double-click **`start.bat`**.

## The GUI

| Page | What to show your teacher |
|---|---|
| Overview | Problem, the 5 agents, presentation script |
| Live Simulation | Press **Start shift**. Messages fly between agents, patients move into beds, the narrator explains each step, and the checklist lights up all 14 requirements |
| Reasoning Lab | Run any technique on any patient: CoT steps, self-consistency votes, the Tree-of-Thought tree, ReAct cycles, reflection |
| Memory | Episodic memory, vector-retrieval test, each agent's short-term memory |
| Evaluation | Comparison table, charts, heat-map, interpretation, CSV/Markdown download |
| Architecture | Animated system diagram and a map from each requirement to the code |
| AI Connection | Shows the Gemini model and a connection test |

## The brain (LLM)

All agents use **Google Gemini (`gemini-3.5-flash-lite`)**, configured in `config.json` (model, temperature, requests per
minute). An internet connection is needed.

**API key:** create a free key at [aistudio.google.com](https://aistudio.google.com) and put it in a file named
`config.local.json` next to `run.py`:

```json
{ "api_key": "YOUR_GEMINI_API_KEY" }
```

(or set the environment variable `GEMINI_API_KEY`). `config.local.json` is git-ignored, so the key is never published.

* **At most 10 Gemini requests per run** (`max_gemini_requests` in `config.json`). A live-demo shift needs about 8
  (one per patient). After the limit, the agents continue on a built-in offline simulated LLM automatically.
* The comparative evaluation needs hundreds of LLM calls, so it runs on the offline simulated LLM. A real-Gemini spot
  check of the cheaper techniques is in the report and `results/eval_checkpoint.jsonl`.
* Calls are paced to Gemini's free-tier rate limit (15 per minute).

## Project structure

```
run.py                      launcher (GUI / --demo / --evaluate)
config.json                 Gemini model and settings (key goes in config.local.json)
backend/
  knowledge.py              ESI rules (ground truth), protocols (RAG docs), few-shot examples, test cases, demo scenario
  environment.py            simulated ED: beds, arrivals, deterioration, discharges
  communication.py          MessageBus (direct, broadcast, request-response) + Blackboard (shared state)
  agents.py                 Sentinel, Coordinator, Triage Agent, Safety Auditor, Resource Agent
  runtime.py                main decision loop + stopping conditions
  reasoning.py              IO, Few-Shot, CoT, Self-Consistency, Tree of Thought, ReAct, Reflection
  tools.py                  ReAct tools + Safety Auditor checklist
  memory.py                 ShortTermMemory, EpisodicMemory, TF-IDF VectorIndex
  llm.py / simulator.py     Gemini client (rate limiter, retries) + offline fallback LLM
  evaluation.py             comparative experiment, metrics, interpretation
  server.py / events.py     HTTP API + live event stream (SSE) + execution logs
frontend/                   GUI (HTML/CSS/JS, no external libraries)
docs/
  Technical_Report.html     the report (open in a browser and use Print to save as PDF)
  architecture.svg          system architecture diagram
  execution_logs/           demo logs (shift 1 and 2) + comparison results
results/                    evaluation outputs (CSV, Markdown, JSON)
logs/                       execution logs written by every run
```
