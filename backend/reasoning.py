"""
REASONING TECHNIQUES
--------------------
Every technique takes a patient + context and returns a TriageResult with a full,
explainable trace (rendered by the GUI and written to the logs).

  io                - Input-Output prompting (baseline, zero-shot, no reasoning)
  fewshot_io        - Input-Output with few-shot examples (zero- vs few-shot comparison)
  cot               - Chain of Thought (zero-shot)
  fewshot_cot       - Few-Shot Chain of Thought
  self_consistency  - CoT + Self-Consistency (k samples, majority vote)
  tot               - Tree of Thought (generate -> evaluate -> prune -> expand -> select)
  react             - ReAct (Reason -> Act -> Observe loop with tools)
  react_reflection  - ReAct + Reflection (critique -> revise loop)
"""
from __future__ import annotations

import re
import time
from collections import Counter
from dataclasses import dataclass, field

from . import knowledge as K
from .llm import LLM, Meter
from .simulator import parse_esi
from .tools import ToolBox, safety_checklist

TECHNIQUES = {
    "io": "Input-Output",
    "fewshot_io": "Few-Shot IO",
    "cot": "CoT",
    "fewshot_cot": "Few-Shot CoT",
    "self_consistency": "CoT + Self-Consistency",
    "tot": "Tree of Thought",
    "react": "ReAct",
    "react_reflection": "ReAct + Reflection",
}
REQUIRED_TECHNIQUES = ["io", "cot", "fewshot_cot", "self_consistency", "tot", "react", "react_reflection"]

SYSTEM = ("You are an experienced emergency-department triage nurse. You assign Emergency Severity "
          "Index (ESI) levels 1 (most urgent) to 5 (least urgent).")

# Loop stopping conditions (documented constants)
SC_SAMPLES = 5          # self-consistency: max independent samples
TOT_BREADTH = 3         # tree of thought: candidate branches at depth 1
TOT_BEAM = 2            # tree of thought: branches kept after pruning
REACT_MAX_STEPS = 6     # ReAct: hard limit on Reason-Act-Observe cycles
REFLECT_MAX_ROUNDS = 2  # reflection: max critique/revise rounds


@dataclass
class Context:
    """What the agent knows besides the case: memory, feedback, examples."""
    lessons: list = field(default_factory=list)        # episodic memory hits
    stm_note: str = ""                                 # short-term memory summary
    trend_alert: bool = False                          # deterioration detected from STM
    feedback: list = field(default_factory=list)       # reflection issues
    episodic: object = None                            # EpisodicMemory (for recall tool)
    memory_enabled: bool = False

    def prompt_block(self) -> str:
        parts = []
        if self.stm_note:
            parts.append("SHORT-TERM MEMORY: " + self.stm_note)
        if self.lessons:
            parts.append("LESSONS FROM EPISODIC MEMORY:\n" + "\n".join(f"- {l['lesson']}" for l in self.lessons))
        return ("\n\n" + "\n".join(parts)) if parts else ""

    def meta(self) -> dict:
        return dict(lesson_patterns=[l["pattern"] for l in self.lessons], trend_alert=self.trend_alert)


@dataclass
class TriageResult:
    technique: str
    esi: int | None
    steps: list            # [{type, title, text, ...}] -> GUI timeline
    meter: Meter
    wall: float
    extra: dict = field(default_factory=dict)

    @property
    def seconds(self):
        # sum of the model's response times (excludes rate-limit waiting, so techniques compare fairly)
        return round(self.meter.latency, 3)

    def as_dict(self, patient: dict | None = None):
        d = dict(technique=self.technique, technique_name=TECHNIQUES.get(self.technique, self.technique),
                 esi=self.esi, steps=self.steps, usage=self.meter.as_dict(), seconds=self.seconds,
                 reasoning_steps=self.extra.get("reasoning_steps", len(self.steps)), extra=self.extra)
        if patient and "ground_truth" in patient:
            d["ground_truth"] = patient["ground_truth"]
            d["correct"] = self.esi == patient["ground_truth"]
        return d


def _examples_block():
    lines = ["Here are solved examples:"]
    for i, e in enumerate(K.FEW_SHOT_EXAMPLES, 1):
        lines.append(f"Example {i}: {e['case']}\nReasoning: {e['reasoning']}\nAnswer: ESI {e['answer']}")
    return "\n\n".join(lines)


EX_PATTERNS = [e["pattern"] for e in K.FEW_SHOT_EXAMPLES]


def _clamp(e):
    return e if e in (1, 2, 3, 4, 5) else None


# ---------------------------------------------------------------- 1. IO
def run_io(llm: LLM, p: dict, ctx: Context, few_shot=False) -> TriageResult:
    t0, m = time.perf_counter(), Meter()
    ex = _examples_block() + "\n\n" if few_shot else ""
    user = (f"{ex}Assign the ESI level for this patient. Reply ONLY with 'ESI: <number>'.\n\n"
            f"{K.patient_card(p)}{ctx.prompt_block()}")
    meta = dict(task="triage_io", patient=p, example_patterns=EX_PATTERNS if few_shot else [], **ctx.meta())
    r = llm.complete(SYSTEM, user, meta, meter=m)
    esi = _clamp(parse_esi(r.text))
    steps = [dict(type="prompt", title="Direct prompt" + (" + 3 examples" if few_shot else " (zero-shot)"), text=user),
             dict(type="answer", title="Model answer", text=r.text.strip(), esi=esi)]
    return TriageResult("fewshot_io" if few_shot else "io", esi, steps, m, time.perf_counter() - t0,
                        dict(reasoning_steps=1, simulated=llm.is_simulated))


# ---------------------------------------------------------------- 2. CoT
def _cot_call(llm, p, ctx, few_shot, m, temperature=None, label="cot"):
    ex = _examples_block() + "\n\n" if few_shot else ""
    user = (f"{K.ESI_GUIDE}\n\n{ex}Think step by step through decision points A, B, C, D. "
            f"Write one short line per step as 'Step n: ...' and finish with 'Final ESI: <number>'.\n\n"
            f"{K.patient_card(p)}{ctx.prompt_block()}")
    meta = dict(task="triage_cot", patient=p, example_patterns=EX_PATTERNS if few_shot else [], **ctx.meta())
    r = llm.complete(SYSTEM, user, meta, temperature=temperature, meter=m, label=label)
    return user, r.text.strip(), _clamp(parse_esi(r.text))


def _split_steps(text):
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    return [l for l in lines if not re.match(r"final esi", l, re.I)] or lines


def run_cot(llm: LLM, p: dict, ctx: Context, few_shot=False) -> TriageResult:
    t0, m = time.perf_counter(), Meter()
    user, text, esi = _cot_call(llm, p, ctx, few_shot, m)
    chain = _split_steps(text)
    steps = [dict(type="prompt", title="CoT prompt" + (" + 3 examples" if few_shot else " (zero-shot)"), text=user)]
    steps += [dict(type="thought", title=f"Step {i + 1}", text=re.sub(r"^Step \d+:\s*", "", s)) for i, s in enumerate(chain)]
    steps.append(dict(type="answer", title="Final decision", text=f"ESI {esi}", esi=esi))
    return TriageResult("fewshot_cot" if few_shot else "cot", esi, steps, m, time.perf_counter() - t0,
                        dict(reasoning_steps=len(chain), simulated=llm.is_simulated))


# ------------------------------------------------- 3. CoT + Self-Consistency
def run_self_consistency(llm: LLM, p: dict, ctx: Context, k: int = SC_SAMPLES) -> TriageResult:
    """k independent CoT samples (temperature 0.9). Majority vote; ties -> the MORE urgent
    level (safety-first). Early stop when a level already has a strict majority of k."""
    t0, m = time.perf_counter(), Meter()
    votes, samples, steps = Counter(), [], []
    stop_reason = f"all {k} samples drawn"
    for i in range(k):
        _, text, esi = _cot_call(llm, p, ctx, False, m, temperature=0.9, label=f"sample {i + 1}")
        samples.append(dict(i=i + 1, esi=esi, chain=_split_steps(text)))
        if esi:
            votes[esi] += 1
        steps.append(dict(type="sample", title=f"Sample {i + 1}", text=" | ".join(_split_steps(text)[-2:]), esi=esi))
        if votes and votes.most_common(1)[0][1] > k // 2:
            stop_reason = f"early stop: ESI {votes.most_common(1)[0][0]} reached a majority ({votes.most_common(1)[0][1]}/{k})"
            break
    if votes:
        top = max(votes.values())
        esi = min(e for e, c in votes.items() if c == top)
    else:
        esi = None
    steps.append(dict(type="vote", title="Majority vote", text=stop_reason,
                      votes={str(e): c for e, c in sorted(votes.items())}, esi=esi))
    return TriageResult("self_consistency", esi, steps, m, time.perf_counter() - t0,
                        dict(reasoning_steps=sum(len(s["chain"]) for s in samples), samples=samples,
                             votes=dict(votes), simulated=llm.is_simulated))


# ---------------------------------------------------------- 4. Tree of Thought
def _score(text):
    m = re.search(r"Score:\s*([\d.]+)", text)
    return float(m.group(1)) if m else 0.0


def run_tot(llm: LLM, p: dict, ctx: Context) -> TriageResult:
    """BFS Tree of Thought: depth 1 generates TOT_BREADTH hypotheses, each is scored by an
    evaluator prompt, the best TOT_BEAM survive (others pruned), each survivor is expanded
    by a verification thought, re-scored, and the best leaf is selected (ties -> more urgent).
    Stops at depth 2 (fixed search budget)."""
    t0, m = time.perf_counter(), Meter()
    card = K.patient_card(p) + ctx.prompt_block()
    nodes = [dict(id="root", parent=None, depth=0, label=f"{p['id']}: {p['complaint']}", esi=None, score=None,
                  status="root")]
    user = (f"{K.ESI_GUIDE}\n\nPropose {TOT_BREADTH} DIFFERENT candidate ESI levels for this patient, each as a "
            f"separate line 'Branch n: ESI <number> - <one-line rationale>'.\n\n{card}")
    r = llm.complete(SYSTEM, user, dict(task="tot_generate", patient=p, n=TOT_BREADTH, **ctx.meta()), meter=m,
                     label="generate")
    branches = []
    for mm in re.finditer(r"Branch\s*\d+\s*:\s*ESI\s*([1-5])\s*[-:—]?\s*(.*)", r.text, re.I):
        e = int(mm.group(1))
        if e not in [b["esi"] for b in branches]:
            branches.append(dict(esi=e, why=mm.group(2).strip()))
    if not branches:
        e = parse_esi(r.text) or 3
        branches = [dict(esi=e, why="single proposal")]
    branches = branches[:TOT_BREADTH]

    def evaluate(esi, why, label):
        u = (f"{K.ESI_GUIDE}\n\nEvaluate this candidate triage decision. Be strict about UNDER-triage.\n"
             f"Candidate: ESI {esi} - {why}\nReply 'Score: <0-10>/10 - <reason>'.\n\n{card}")
        rr = llm.complete(SYSTEM, u, dict(task="tot_evaluate", patient=p, candidate=esi, **ctx.meta()),
                          meter=m, label=label)
        return _score(rr.text), rr.text.strip()

    for i, b in enumerate(branches):
        b["score"], b["eval"] = evaluate(b["esi"], b["why"], f"evaluate b{i + 1}")
        b["id"] = f"b{i + 1}"
        nodes.append(dict(id=b["id"], parent="root", depth=1, label=f"ESI {b['esi']}", why=b["why"],
                          esi=b["esi"], score=b["score"], eval=b["eval"], status="kept"))
    ranked = sorted(branches, key=lambda b: (-b["score"], b["esi"]))
    keep = ranked[:TOT_BEAM]
    for b in ranked[TOT_BEAM:]:
        next(n for n in nodes if n["id"] == b["id"])["status"] = "pruned"

    leaves = []
    for b in keep:
        u = (f"{K.ESI_GUIDE}\n\nVerify the candidate ESI {b['esi']} by re-checking each decision point. "
             f"If it is wrong, correct it by one level. Finish with 'Verified ESI: <number> - <reason>'.\n\n{card}")
        rr = llm.complete(SYSTEM, u, dict(task="tot_expand", patient=p, candidate=b["esi"], **ctx.meta()), meter=m,
                          label=f"expand {b['id']}")
        e2 = _clamp(parse_esi(rr.text)) or b["esi"]
        s2, ev2 = evaluate(e2, rr.text.strip().splitlines()[-1], f"evaluate {b['id']}.1")
        leaf = dict(id=b["id"] + ".1", parent=b["id"], depth=2, label=f"ESI {e2}", why=rr.text.strip(),
                    esi=e2, score=s2, eval=ev2, status="kept")
        nodes.append(leaf)
        leaves.append(leaf)
    best = sorted(leaves, key=lambda n: (-n["score"], n["esi"]))[0]
    best["status"] = "selected"
    parent = next(n for n in nodes if n["id"] == best["parent"])
    parent["status"] = "selected"
    steps = [dict(type="tree", title="Tree of Thought search",
                  text=f"{len(branches)} branches generated, {len(ranked) - len(keep)} pruned, "
                       f"{len(leaves)} expanded; selected ESI {best['esi']} (score {best['score']}/10)",
                  nodes=nodes, esi=best["esi"])]
    for n in nodes[1:]:
        steps.append(dict(type="branch", title=f"{n['id']} ({n['status']})",
                          text=f"ESI {n['esi']} - score {n['score']}/10. {n.get('why', '')[:160]}", esi=n["esi"]))
    steps.append(dict(type="answer", title="Selected path", text=f"root -> {parent['id']} -> {best['id']}: ESI {best['esi']}",
                      esi=best["esi"]))
    return TriageResult("tot", best["esi"], steps, m, time.perf_counter() - t0,
                        dict(reasoning_steps=len(nodes) - 1, nodes=nodes, simulated=llm.is_simulated))


# ---------------------------------------------------------------- 5. ReAct
REACT_FORMAT = ("Use this exact format, ONE action per reply:\n"
                "Thought: <your reasoning>\nAction: <tool_name>[<input>]\n"
                "When you are certain, reply instead with:\nThought: <reasoning>\nFinal Answer: ESI <number>")


def run_react(llm: LLM, p: dict, ctx: Context, max_steps: int = REACT_MAX_STEPS) -> TriageResult:
    """Reason -> Act -> Observe loop. Termination: 'Final Answer' produced, OR max_steps reached
    (then forced final answer), OR the same action repeated twice (loop guard)."""
    t0, m = time.perf_counter(), Meter()
    tools = ToolBox(p, ctx.episodic, ctx.memory_enabled)
    tool_desc = "\n".join(f"- {d}" for d in tools.available().values())
    scratch, steps, obs_facts = "", [], {}
    sim_state, lessons = {}, list(ctx.meta()["lesson_patterns"])
    esi, stop_reason, prev_action = None, "", None
    for step in range(1, max_steps + 1):
        user = (f"{K.ESI_GUIDE}\n\nYou can use these tools:\n{tool_desc}\n\n{REACT_FORMAT}\n\n"
                f"{K.patient_card(p)}{ctx.prompt_block()}\n\n{scratch}")
        meta = dict(task="react_step", patient=p, observations=obs_facts, sim_state=sim_state,
                    memory_enabled=tools.memory_enabled, lesson_patterns=lessons, trend_alert=ctx.trend_alert)
        r = llm.complete(SYSTEM, user, meta, meter=m, label=f"react step {step}")
        text = r.text.strip()
        thought = re.search(r"Thought:\s*(.*?)(?:\n(?:Action|Final Answer):|$)", text, re.S | re.I)
        thought = thought.group(1).strip() if thought else text.split("\n")[0]
        fa = re.search(r"Final Answer:\s*(.*)", text, re.I)
        if fa:
            esi = _clamp(parse_esi(fa.group(1)))
            steps.append(dict(type="thought", title=f"Cycle {step} - Reason", text=thought))
            steps.append(dict(type="answer", title="Final Answer", text=fa.group(1).strip(), esi=esi))
            stop_reason = f"'Final Answer' produced at cycle {step}"
            break
        act = re.search(r"Action:\s*([a-z_]+)\s*\[(.*?)\]", text, re.I | re.S)
        if not act:
            scratch += f"\n{text}\nObservation: Invalid format. Use 'Action: tool[input]' or 'Final Answer: ESI n'.\n"
            steps.append(dict(type="thought", title=f"Cycle {step} - Reason", text=thought + " (no valid action)"))
            continue
        name, arg = act.group(1).lower(), act.group(2).strip()
        if (name, arg) == prev_action:
            stop_reason = "loop guard: same action repeated"
            break
        prev_action = (name, arg)
        res = tools.run(name, arg)
        obs_facts[name] = res["facts"]
        if name == "recall_memory":
            lessons += res["facts"].get("lessons", [])
        steps.append(dict(type="thought", title=f"Cycle {step} - Reason", text=thought))
        steps.append(dict(type="action", title=f"Cycle {step} - Act", text=f"{name}[{arg[:80]}]"))
        steps.append(dict(type="observation", title=f"Cycle {step} - Observe", text=res["observation"]))
        scratch += f"\nThought: {thought}\nAction: {name}[{arg}]\nObservation: {res['observation']}\n"
    if esi is None:
        if not stop_reason:
            stop_reason = f"max cycles ({max_steps}) reached - forced final answer"
        user = (f"{K.ESI_GUIDE}\n\n{K.patient_card(p)}\n\n{scratch}\n\nGive your final answer now as "
                f"'Final Answer: ESI <number>'.")
        r = llm.complete(SYSTEM, user, dict(task="react_final", patient=p, observations=obs_facts,
                                            lesson_patterns=lessons), meter=m, label="react forced")
        esi = _clamp(parse_esi(r.text))
        steps.append(dict(type="answer", title="Final Answer (forced)", text=r.text.strip()[-120:], esi=esi))
    steps.append(dict(type="stop", title="Termination rule", text=stop_reason))
    cycles = sum(1 for s in steps if s["type"] == "action") + 1
    return TriageResult("react", esi, steps, m, time.perf_counter() - t0,
                        dict(reasoning_steps=cycles, stop_reason=stop_reason, simulated=llm.is_simulated))


# ------------------------------------------------------------- 6. Reflection
def critique_once(llm: LLM, p: dict, esi, meter: Meter, critic_name="Safety Auditor", label="critique",
                  use_llm=True):
    """Evaluate an output and detect weaknesses (checklist tool + LLM critic)."""
    """Decision rule (safety-first, prevents endless flip-flopping):
       * any checklist issue                         -> REVISE
       * clean checklist, LLM critic wants a MORE urgent level -> REVISE (over-triage is the safe error)
       * otherwise                                   -> APPROVE (LLM comments are kept as notes)"""
    issues = safety_checklist(p, esi or 3)
    if not use_llm:  # checklist-only critique (saves an LLM request)
        text = ("VERDICT: REVISE\n" + "\n".join("- " + i["text"] for i in issues)) if issues else \
            "VERDICT: APPROVE\nAll safety-checklist items passed."
        return ("REVISE" if issues else "APPROVE"), issues, text
    u = (f"{K.ESI_GUIDE}\n\nYou are the {critic_name}. Critique this triage decision: ESI {esi}.\n"
         f"Automated checklist findings: {[i['text'] for i in issues] or 'none'}\n"
         f"Reply on the first line 'VERDICT: APPROVE' or 'VERDICT: REVISE', on the second line "
         f"'Suggested ESI: <number>', then at most two short sentences explaining why.\n\n{K.patient_card(p)}")
    r = llm.complete(SYSTEM, u, dict(task="critique", patient=p, issues=issues, draft=esi), meter=meter, label=label)
    m = re.search(r"Suggested ESI:\s*([1-5])", r.text, re.I)
    suggested = int(m.group(1)) if m else None
    llm_revise = bool(re.search(r"VERDICT:\s*REVISE", r.text, re.I))
    if issues:
        verdict = "REVISE"
    elif llm_revise and suggested and esi and suggested < esi:
        verdict = "REVISE"
        issues = [dict(flag="llm", severity="minor",
                       text=f"Critic suggests the MORE urgent ESI {suggested}: " + r.text.strip()[:250])]
    else:
        verdict = "APPROVE"
    return verdict, issues, r.text.strip()


def revise_once(llm: LLM, p: dict, esi, issues, ctx: Context, meter: Meter, critic_name="Safety Auditor",
                label="revise"):
    """Revise the answer using the critic's feedback."""
    u = (f"{K.ESI_GUIDE}\n\nYour previous decision was ESI {esi}. The {critic_name} gave this feedback:\n"
         + "\n".join(f"- {i['text']}" for i in issues) +
         f"\nRevise your decision. Reply 'Revised ESI: <number> - <reason>'.\n\n{K.patient_card(p)}{ctx.prompt_block()}")
    r = llm.complete(SYSTEM, u, dict(task="revise", patient=p, draft=esi, issues=issues, **ctx.meta()), meter=meter,
                     label=label)
    return (_clamp(parse_esi(r.text)) or esi), r.text.strip()


def reflect(llm: LLM, p: dict, draft: TriageResult, ctx: Context, max_rounds: int = REFLECT_MAX_ROUNDS,
            critic_name: str = "Safety Auditor") -> dict:
    """Evaluate -> detect weaknesses -> revise. Stops when the critic APPROVES or after max_rounds."""
    m = draft.meter
    esi, rounds, history = draft.esi, 0, []
    stop_reason = ""
    while True:
        verdict, issues, text = critique_once(llm, p, esi, m, critic_name, label=f"critique {rounds + 1}")
        history.append(dict(round=rounds + 1, esi=esi, verdict=verdict, issues=issues, critique=text))
        if verdict == "APPROVE":
            stop_reason = f"critic approved at round {rounds + 1}"
            break
        if rounds >= max_rounds:
            stop_reason = f"max reflection rounds ({max_rounds}) reached"
            break
        new, text = revise_once(llm, p, esi, issues, ctx, m, critic_name, label=f"revise {rounds + 1}")
        history[-1]["revision"] = text
        history[-1]["revised_esi"] = new
        rounds += 1
        if new == esi:
            stop_reason = f"revision kept ESI {esi} (converged) at round {rounds}"
            break
        esi = new
    return dict(final_esi=esi, initial_esi=draft.esi, rounds=rounds, history=history, stop_reason=stop_reason,
                changed=esi != draft.esi)


def run_react_reflection(llm: LLM, p: dict, ctx: Context) -> TriageResult:
    t0 = time.perf_counter()
    draft = run_react(llm, p, ctx)
    ref = reflect(llm, p, draft, ctx)
    steps = list(draft.steps)
    for h in ref["history"]:
        steps.append(dict(type="critique", title=f"Reflection round {h['round']} - {h['verdict']}",
                          text=h["critique"], esi=h["esi"], issues=h["issues"]))
        if "revision" in h:
            steps.append(dict(type="revision", title=f"Revision {h['round']}", text=h["revision"], esi=h["revised_esi"]))
    steps.append(dict(type="answer", title="Final (after reflection)",
                      text=f"ESI {ref['initial_esi']} -> ESI {ref['final_esi']} ({ref['stop_reason']})",
                      esi=ref["final_esi"]))
    return TriageResult("react_reflection", ref["final_esi"], steps, draft.meter, time.perf_counter() - t0,
                        dict(reasoning_steps=draft.extra["reasoning_steps"] + 2 * len(ref["history"]),
                             reflection=ref, simulated=llm.is_simulated))


def run_technique(name: str, llm: LLM, p: dict, ctx: Context | None = None) -> TriageResult:
    ctx = ctx or Context()
    if name == "io":
        return run_io(llm, p, ctx)
    if name == "fewshot_io":
        return run_io(llm, p, ctx, few_shot=True)
    if name == "cot":
        return run_cot(llm, p, ctx)
    if name == "fewshot_cot":
        return run_cot(llm, p, ctx, few_shot=True)
    if name == "self_consistency":
        return run_self_consistency(llm, p, ctx)
    if name == "tot":
        return run_tot(llm, p, ctx)
    if name == "react":
        return run_react(llm, p, ctx)
    if name == "react_reflection":
        return run_react_reflection(llm, p, ctx)
    raise ValueError(f"unknown technique {name}")
