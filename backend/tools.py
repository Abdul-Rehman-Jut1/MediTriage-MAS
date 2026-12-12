"""
EXTERNAL TOOLS (used in the ReAct Reason-Act-Observe cycle) and the Safety
Auditor's reflection checklist. Tools return exact, verifiable facts.
"""
from __future__ import annotations

from . import knowledge as K
from .memory import VectorIndex

PROTOCOL_INDEX = VectorIndex()
for _d in K.PROTOCOLS:
    PROTOCOL_INDEX.add(_d["id"], _d["title"] + ". " + _d["text"], _d)

TOOL_SPECS = {
    "check_vitals": "check_vitals[patient_id] -> life-threat criteria (decision point A), shock index and danger-zone vitals (D)",
    "screen_red_flags": "screen_red_flags[patient_id] -> matches the case against high-risk protocols (decision point B)",
    "estimate_resources": "estimate_resources[patient_id] -> counts distinct ESI resource categories (decision point C)",
    "lookup_protocol": "lookup_protocol[free text query] -> retrieves the most relevant triage protocol (RAG)",
    "recall_memory": "recall_memory[free text query] -> searches episodic memory for similar past cases and lessons",
}


class ToolBox:
    def __init__(self, patient: dict, episodic=None, memory_enabled: bool = False):
        self.patient = patient
        self.episodic = episodic
        self.memory_enabled = memory_enabled and episodic is not None

    def available(self) -> dict:
        return {k: v for k, v in TOOL_SPECS.items() if k != "recall_memory" or self.memory_enabled}

    def run(self, name: str, arg: str) -> dict:
        name = name.strip().lower()
        p = self.patient
        try:
            if name == "check_vitals":
                life, dz = K.life_threat_findings(p), K.danger_zone(p)
                si = p["vitals"]["hr"] / p["vitals"]["sbp"]
                obs = (f"Shock index {si:.2f}. Life-threat criteria: {'; '.join(life) if life else 'NONE'}. "
                       f"Danger-zone vitals: {'; '.join(dz) if dz else 'none'}.")
                return dict(ok=True, observation=obs, facts=dict(life=life, danger=dz))
            if name == "screen_red_flags":
                hi = K.high_risk_findings(p)
                obs = ("HIGH-RISK match: " + "; ".join(h["desc"] for h in hi)) if hi else "No high-risk protocol matched."
                return dict(ok=True, observation=obs, facts=dict(high=[h["id"] for h in hi]))
            if name == "estimate_resources":
                n, cats = K.count_resources(p)
                non = [w for w in p["workup"] if w in K.NON_RESOURCES]
                obs = (f"{n} resource(s): {', '.join(cats) or 'none'}."
                       + (f" Not counted (not ESI resources): {', '.join(non)}." if non else ""))
                return dict(ok=True, observation=obs, facts=dict(resources=n))
            if name == "lookup_protocol":
                hits = PROTOCOL_INDEX.search(arg or K.patient_summary(p), k=2)
                obs = " | ".join(f"[{h['payload']['title']}] {h['payload']['text']}" for h in hits) or "No protocol found."
                return dict(ok=True, observation=obs, facts=dict(protocols=[h["id"] for h in hits]))
            if name == "recall_memory":
                if not self.memory_enabled:
                    return dict(ok=False, observation="Episodic memory is disabled for this run.", facts={})
                eps = self.episodic.retrieve(arg or K.patient_summary(p), agent="Triage Agent")
                if not eps:
                    return dict(ok=True, observation="No similar past episode found.", facts=dict(lessons=[]))
                obs = " | ".join(f"(sim {e['similarity']}) {e['lesson']}" for e in eps)
                return dict(ok=True, observation=obs, facts=dict(lessons=[e["pattern"] for e in eps]))
            return dict(ok=False, observation=f"Unknown tool '{name}'. Available: {', '.join(self.available())}",
                        facts={})
        except Exception as e:  # tools must never crash the agent loop
            return dict(ok=False, observation=f"Tool error: {e}", facts={})


def safety_checklist(p: dict, esi: int) -> list[dict]:
    """Reflection checklist used by the Safety Auditor to detect weaknesses in a triage decision."""
    issues = []
    life, high = K.life_threat_findings(p), K.high_risk_findings(p)
    n, cats = K.count_resources(p)
    dz = K.danger_zone(p)
    if life and esi > 1:
        issues.append(dict(flag="life", severity="critical",
                           text=f"UNDER-TRIAGE: life-threat criteria present ({'; '.join(life)}) but ESI {esi} was assigned."))
    elif high and esi > 2:
        issues.append(dict(flag="high_risk", severity="critical",
                           text=f"UNDER-TRIAGE: high-risk pattern missed - {'; '.join(h['desc'] for h in high)}."))
    elif not life and not high:
        expected = K.esi_from_facts(False, False, n, bool(dz))
        if esi in (3, 4, 5) or expected in (3, 4, 5):
            if expected == 2 and esi > 2:
                issues.append(dict(flag="danger", severity="major",
                                   text=f"Danger-zone vitals ({'; '.join(dz)}) with {n} resources require ESI 2."))
            elif esi != expected:
                issues.append(dict(flag="resources", severity="minor",
                                   text=f"Resource count is {n} ({', '.join(cats) or 'none'}) which maps to ESI {expected}, not ESI {esi}."))
        if esi == 1 and not life:
            issues.append(dict(flag="over_triage", severity="minor",
                               text="OVER-TRIAGE: no immediate life-saving intervention is required."))
    return issues
