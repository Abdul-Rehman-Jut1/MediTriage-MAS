"""
OFFLINE SIMULATED LLM ("SimClinician")
--------------------------------------
Lets the whole multi-agent system run with NO API key and NO internet.

It is NOT an oracle: it imitates a stochastic language model that knows the ESI
algorithm but *perceives* the case imperfectly. Every clinical "skill" can be missed
with a probability that depends on how much explicit reasoning the prompting
technique forces (a documented, transparent assumption):

    skill                       IO     CoT    ToT-evaluator
    spot life threat           0.15   0.05      0.03
    spot obvious high risk     0.25   0.08      0.05
    spot ATYPICAL high risk    0.90   0.60      0.40
    notice danger-zone vitals  0.55   0.22      0.10
    count resources wrong      0.40   0.22      0.12
    random gut-feeling slip    0.15   0.04      0.02

Context in the prompt changes those probabilities exactly like it would for an LLM:
  * few-shot example covering the pattern  -> miss probability x0.3
  * episodic-memory lesson on the pattern   -> miss probability 0.03
  * short-term memory showing deterioration -> life-threat miss x0.2
  * reflection feedback naming the issue    -> issue is fixed (92% compliance)
  * ReAct tool observations                 -> those facts are exact

The agent code (loops, prompts, voting, branching, tools, memory, reflection)
is identical for simulated and real LLMs; only the "brain" is swapped.
"""
from __future__ import annotations

import random
import re

from . import knowledge as K

PROFILES = {
    "io":       dict(life=0.15, obvious=0.25, atypical=0.90, danger=0.55, res=0.40, gestalt=0.15),
    "cot":      dict(life=0.05, obvious=0.08, atypical=0.60, danger=0.22, res=0.22, gestalt=0.04),
    "evaluator": dict(life=0.03, obvious=0.05, atypical=0.40, danger=0.10, res=0.12, gestalt=0.02),
}

LEVEL_RATIONALE = {
    1: "treat as an immediate life threat needing resuscitation",
    2: "high-risk presentation / danger-zone vitals - must be seen within 10 minutes",
    3: "stable but needs two or more resources",
    4: "stable, needs a single resource",
    5: "stable, needs no resources",
}


class SimClinician:
    def __init__(self, seed: int | None = None):
        self.rng = random.Random(seed)

    # ------------------------------------------------------------------ core
    def perceive(self, p: dict, prof_name: str, meta: dict) -> dict:
        prof = dict(PROFILES[prof_name])
        r = self.rng
        covered = set(meta.get("example_patterns", []))
        lessons = set(meta.get("lesson_patterns", []))
        feedback = set(meta.get("feedback_flags", []))
        trend = meta.get("trend_alert", False)
        obs = meta.get("observations", {})  # exact facts from ReAct tools

        life_all = K.life_threat_findings(p)
        high_all = K.high_risk_findings(p)
        n_true, cats = K.count_resources(p)
        dz_all = K.danger_zone(p)

        # A - life threat
        if "check_vitals" in obs or "life" in feedback:
            life = life_all
        else:
            pm = prof["life"] * (0.2 if trend else 1.0)
            life = [f for f in life_all if r.random() > pm]
        # B - high risk
        high = []
        for h in high_all:
            if "screen_red_flags" in obs or "high_risk" in feedback:
                high.append(h)
                continue
            pm = prof[h["kind"]]
            if h["id"] in covered:
                pm *= 0.3
            if h["id"] in lessons:
                pm = 0.03
            if r.random() > pm:
                high.append(h)
        # C - resources
        n, res_note = n_true, ""
        if "estimate_resources" not in obs and "resources" not in feedback:
            pm = prof["res"] * (0.4 if "resources" in covered else 1.0)
            if r.random() < pm:
                delta = r.choice([-1, 1])
                n = max(0, n_true + delta)
                if delta > 0:
                    non = [w for w in p["workup"] if w in K.NON_RESOURCES]
                    res_note = (f" (counted '{non[0]}' as a resource)" if non else " (double-counted a category)")
                else:
                    res_note = " (overlooked one category)"
        # D - danger zone
        if "check_vitals" in obs or "danger" in feedback:
            dz = dz_all
        else:
            pm = prof["danger"] * (0.4 if "danger" in covered else 1.0) * (0.3 if trend else 1.0)
            dz = dz_all if r.random() > pm else []

        esi = K.esi_from_facts(bool(life), bool(high), n, bool(dz))
        slip = False
        if not feedback and r.random() < prof["gestalt"]:
            esi = min(5, max(1, esi + r.choice([-1, 1])))
            slip = True
        return dict(life=life, high=high, n=n, cats=cats, res_note=res_note, dz=dz, esi=esi, slip=slip)

    def steps_text(self, p: dict, f: dict) -> list[str]:
        steps = []
        if f["life"]:
            steps.append("A (life threat): YES - " + "; ".join(f["life"]))
        else:
            steps.append("A (life threat): no immediate life-saving intervention needed")
        if not f["life"]:
            if f["high"]:
                steps.append("B (high risk): YES - " + "; ".join(h["desc"] for h in f["high"]))
            else:
                steps.append("B (high risk): no high-risk features identified")
            if not f["high"]:
                cats = ", ".join(f["cats"]) or "none"
                steps.append(f"C (resources): {cats} -> {f['n']} resource(s){f['res_note']}")
                if f["n"] >= 2:
                    steps.append("D (danger zone): " + ("YES - " + "; ".join(f["dz"]) if f["dz"]
                                                       else "vitals not in danger zone"))
        if f["slip"]:
            steps.append("Overall impression adjusted by clinical gestalt")
        return steps

    # --------------------------------------------------------------- dispatch
    def respond(self, meta: dict) -> str:
        task = meta.get("task", "")
        p = meta.get("patient")
        fn = getattr(self, "_t_" + task, None)
        if fn is None:
            return "OK"
        return fn(p, meta)

    def _t_ping(self, p, meta):
        return "pong - offline simulated LLM is ready"

    def _t_triage_io(self, p, meta):
        f = self.perceive(p, "io", meta)
        return f"ESI: {f['esi']}"

    def _t_triage_cot(self, p, meta):
        f = self.perceive(p, "cot", meta)
        steps = self.steps_text(p, f)
        lines = [f"Step {i + 1}: {s}" for i, s in enumerate(steps)]
        if meta.get("lesson_patterns"):
            lines.insert(0, "Memory: a similar past case taught me to check for atypical presentations.")
        if meta.get("trend_alert"):
            lines.insert(0, "Short-term memory: vitals are WORSENING compared with the last assessment.")
        lines.append(f"Final ESI: {f['esi']}")
        return "\n".join(lines)

    def _t_tot_generate(self, p, meta):
        f = self.perceive(p, "cot", meta)
        base = f["esi"]
        cands = [base]
        for c in (base - 1, base + 1, base - 2, base + 2):
            if 1 <= c <= 5 and c not in cands:
                cands.append(c)
            if len(cands) == meta.get("n", 3):
                break
        self.rng.shuffle(cands)
        return "\n".join(f"Branch {i + 1}: ESI {c} - {LEVEL_RATIONALE[c]}" for i, c in enumerate(cands))

    def _t_tot_evaluate(self, p, meta):
        cand = meta["candidate"]
        f = self.perceive(p, "evaluator", meta)
        diff = cand - f["esi"]
        score = 10 - 3.2 * abs(diff) - (1.0 if diff > 0 else 0) + self.rng.uniform(-0.7, 0.7)
        score = round(max(0.0, min(10.0, score)), 1)
        reason = "consistent with ESI decision points" if diff == 0 else (
            "risk of UNDER-triage" if diff > 0 else "possible over-triage")
        return f"Score: {score}/10 - {reason}"

    def _t_tot_expand(self, p, meta):
        cand = meta["candidate"]
        f = self.perceive(p, "evaluator", meta)
        if f["esi"] != cand and self.rng.random() < 0.7:
            new = f["esi"]
            check = "re-checking the decision points changes my view: " + self.steps_text(p, f)[-1]
        else:
            new = cand
            check = ("re-checked decision points A-D, the candidate holds" if f["esi"] == cand
                     else "re-checked, no convincing reason to change the candidate")
        return f"Check: {check}\nVerified ESI: {new} - {LEVEL_RATIONALE[new]}"

    def _t_react_step(self, p, meta):
        obs = meta.get("observations", {})
        pid = p["id"]
        if "check_vitals" not in obs:
            return (f"Thought: First I must rule out an immediate life threat, so I check the vital signs.\n"
                    f"Action: check_vitals[{pid}]")
        if meta.get("memory_enabled") and "recall_memory" not in obs:
            return ("Thought: Have I seen a similar case before? I will search episodic memory.\n"
                    f"Action: recall_memory[{K.patient_summary(p)}]")
        st = meta.setdefault("sim_state", {})  # private, persists across steps of one ReAct run
        if "screen_red_flags" not in obs and not st.get("skip_screen"):
            if self.rng.random() < 0.7 or meta.get("lesson_patterns"):
                return ("Thought: Next, decision point B - I screen the case against high-risk protocols.\n"
                        f"Action: screen_red_flags[{pid}]")
            st["skip_screen"] = True
        if "estimate_resources" not in obs:
            return ("Thought: Now I count the resource categories this patient will need.\n"
                    f"Action: estimate_resources[{pid}]")
        f = self.perceive(p, "cot", meta)
        why = self.steps_text(p, f)[-1]
        return f"Thought: I have enough information. {why}.\nFinal Answer: ESI {f['esi']}"

    def _t_react_final(self, p, meta):
        f = self.perceive(p, "cot", meta)
        return f"Final Answer: ESI {f['esi']}"

    def _t_critique(self, p, meta):
        issues = meta.get("issues", [])
        if not issues:
            return f"VERDICT: APPROVE\nSuggested ESI: {meta.get('draft') or ''}\nThe triage level is consistent with the safety checklist."
        return "VERDICT: REVISE\n" + "\n".join(f"- {i['text']}" for i in issues)

    def _t_revise(self, p, meta):
        draft = meta["draft"]
        if self.rng.random() < 0.08:  # stubborn model ignores feedback sometimes
            return f"Revised ESI: {draft} - I keep my original assessment."
        flags = [i["flag"] for i in meta.get("issues", [])]
        m = dict(meta, feedback_flags=flags)
        f = self.perceive(p, "evaluator", m)
        return f"Revised ESI: {f['esi']} - feedback accepted: {self.steps_text(p, f)[-1]}"


def parse_esi(text: str) -> int | None:
    for pat in (r"Final Answer:\s*ESI\s*([1-5])", r"Revised ESI:\s*([1-5])", r"Verified ESI:\s*([1-5])",
                r"Final ESI:\s*([1-5])", r"ESI\s*(?:level)?\s*[:=]?\s*([1-5])"):
        m = re.findall(pat, text, flags=re.I)
        if m:
            return int(m[-1])
    m = re.findall(r"\b([1-5])\b", text)
    return int(m[-1]) if m else None
