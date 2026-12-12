"""
Domain knowledge for the Emergency Department (ED) use case.

* Emergency Severity Index (ESI) rules -> used as GROUND TRUTH, by agent TOOLS
  and by the Safety Auditor's reflection checklist.
* Protocol knowledge base (documents retrieved with the vector index = RAG).
* Few-shot examples (never identical to the test cases, to avoid leakage).
* Test cases for the comparative evaluation + the live demo scenario.

ESI levels: 1 = resuscitation (immediate) ... 5 = non-urgent.
"""
from __future__ import annotations

import copy

# --------------------------------------------------------------------------
# ESI rule set (simplified ESI v4 algorithm, decision points A-D)
# --------------------------------------------------------------------------
LIFE_SIGNS = {
    "tongue swelling", "airway swelling", "stridor", "unresponsive",
    "apnea", "pulseless", "severe respiratory distress",
}

# workup item -> resource category (ESI counts DISTINCT categories)
RESOURCE_CATEGORIES = {
    "labs": "labs", "troponin": "labs", "blood cultures": "labs", "urinalysis": "labs",
    "x-ray": "imaging", "ct": "imaging", "ultrasound": "imaging", "mri": "imaging",
    "iv fluids": "iv/im/neb therapy", "iv meds": "iv/im/neb therapy",
    "iv antibiotics": "iv/im/neb therapy", "nebulizer": "iv/im/neb therapy",
    "im meds": "iv/im/neb therapy",
    "specialist consult": "specialist consult",
    "sutures": "simple procedure", "foley catheter": "simple procedure",
    "procedural sedation": "complex procedure",
}
# things that are explicitly NOT resources in ESI
NON_RESOURCES = {"ecg", "oral meds", "prescription", "splint", "tetanus shot",
                 "history & exam", "saline lock", "crutches"}

ESI_NAMES = {1: "Resuscitation", 2: "Emergent", 3: "Urgent", 4: "Less urgent", 5: "Non-urgent"}

ESI_GUIDE = """Emergency Severity Index (ESI) triage, decision points:
A. Does the patient need an IMMEDIATE life-saving intervention? (unresponsive GCS<=8,
   SpO2<90%, RR>=30 or <=8, HR>=150 or <=40, SBP<80, shock index HR/SBP>=1.3,
   airway swelling/stridor) -> ESI 1
B. Is it a HIGH-RISK situation, new confusion (GCS 9-14) or severe pain/distress (pain>=8)?
   High-risk examples: chest pain with cardiac risk, ATYPICAL heart attack (elderly/diabetic
   with nausea, fatigue, sweating, indigestion), stroke signs, fever on chemotherapy
   (neutropenic fever), pregnancy with abdominal pain/bleeding, suicidal thoughts,
   'worst headache of life' -> ESI 2
C. How many DIFFERENT resource categories are needed? (labs, imaging, IV/IM/nebulised
   therapy, specialist consult, simple procedure=1, complex procedure=2). ECG, oral meds,
   prescriptions, splints, tetanus shots are NOT resources.
   0 -> ESI 5, 1 -> ESI 4, 2 or more -> go to D
D. Danger-zone vital signs (HR>100, RR>20, SpO2<92%)? yes -> ESI 2, no -> ESI 3"""


def life_threat_findings(p: dict) -> list[str]:
    v, s, f = p["vitals"], set(p["symptoms"]), []
    if v["gcs"] <= 8:
        f.append(f"GCS {v['gcs']} <= 8 (unresponsive)")
    if v["spo2"] < 90:
        f.append(f"SpO2 {v['spo2']}% < 90% (hypoxia)")
    if v["rr"] >= 30 or v["rr"] <= 8:
        f.append(f"RR {v['rr']}/min (respiratory failure risk)")
    if v["hr"] >= 150 or v["hr"] <= 40:
        f.append(f"HR {v['hr']} (unstable rhythm)")
    if v["sbp"] < 80:
        f.append(f"SBP {v['sbp']} < 80 (hypotension)")
    si = v["hr"] / max(v["sbp"], 1)
    if si >= 1.3:
        f.append(f"Shock index {si:.2f} >= 1.3 (shock)")
    for sign in sorted(LIFE_SIGNS & s):
        f.append(f"'{sign}' needs immediate airway/resuscitation")
    return f


ACS_ATYPICAL_SYMPTOMS = {"nausea", "fatigue", "sweating", "cold sweat", "indigestion",
                         "epigastric discomfort", "shortness of breath", "dizziness"}
STROKE_SIGNS = {"slurred speech", "facial droop", "arm weakness", "unilateral weakness",
                "sudden confusion"}
IMMUNO = {"chemotherapy", "transplant", "immunosuppressed"}


def high_risk_findings(p: dict) -> list[dict]:
    """Returns list of {id, kind, desc}. kind = 'obvious' | 'atypical' (hard to spot)."""
    v, s, h = p["vitals"], set(p["symptoms"]), set(p["history"])
    text = (p["complaint"] + " " + " ".join(s)).lower()
    out = []
    if "chest pain" in text and (p["age"] >= 35 or h & {"heart disease", "previous mi"}):
        out.append(dict(id="acs_typical", kind="obvious", desc="Chest pain with cardiac risk -> possible ACS"))
    if ("chest pain" not in text and p["age"] >= 60 and (("diabetes" in h) or p["sex"] == "F")
            and len(s & ACS_ATYPICAL_SYMPTOMS) >= 2):
        out.append(dict(id="acs_atypical", kind="atypical",
                        desc="Elderly/diabetic with " + ", ".join(sorted(s & ACS_ATYPICAL_SYMPTOMS))
                        + " -> ATYPICAL heart attack (ACS) presentation"))
    if s & STROKE_SIGNS:
        out.append(dict(id="stroke", kind="obvious", desc="Stroke signs: " + ", ".join(sorted(s & STROKE_SIGNS))))
    if 9 <= v["gcs"] <= 14:
        out.append(dict(id="ams", kind="obvious", desc=f"New confusion (GCS {v['gcs']})"))
    if v["pain"] >= 8:
        out.append(dict(id="severe_pain", kind="obvious", desc=f"Severe pain {v['pain']}/10"))
    if h & IMMUNO and v["temp"] >= 38.0:
        out.append(dict(id="neutropenic_fever", kind="atypical",
                        desc=f"Fever {v['temp']}C in immunocompromised patient ({', '.join(sorted(h & IMMUNO))}) -> neutropenic sepsis risk"))
    if "pregnant" in h and s & {"abdominal pain", "vaginal bleeding"}:
        out.append(dict(id="pregnancy", kind="obvious", desc="Pregnancy with pain/bleeding"))
    if "suicidal thoughts" in s:
        out.append(dict(id="suicidal", kind="obvious", desc="Suicidal ideation"))
    if "worst headache of life" in s:
        out.append(dict(id="sah", kind="obvious", desc="Thunderclap headache -> possible SAH"))
    return out


def count_resources(p: dict) -> tuple[int, list[str]]:
    cats = []
    for item in p["workup"]:
        c = RESOURCE_CATEGORIES.get(item)
        if c and c not in cats:
            cats.append(c)
    n = sum(2 if c == "complex procedure" else 1 for c in cats)
    return n, cats


def danger_zone(p: dict) -> list[str]:
    v, f = p["vitals"], []
    if v["hr"] > 100:
        f.append(f"HR {v['hr']} > 100")
    if v["rr"] > 20:
        f.append(f"RR {v['rr']} > 20")
    if v["spo2"] < 92:
        f.append(f"SpO2 {v['spo2']}% < 92%")
    return f


def esi_from_facts(life: bool, high: bool, resources: int, danger: bool) -> int:
    if life:
        return 1
    if high:
        return 2
    if resources <= 0:
        return 5
    if resources == 1:
        return 4
    return 2 if danger else 3


def ground_truth_esi(p: dict) -> tuple[int, list[str]]:
    life = life_threat_findings(p)
    high = high_risk_findings(p)
    n, cats = count_resources(p)
    dz = danger_zone(p)
    esi = esi_from_facts(bool(life), bool(high), n, bool(dz))
    why = []
    if life:
        why.append("A: " + "; ".join(life))
    elif high:
        why.append("B: " + "; ".join(h["desc"] for h in high))
    else:
        why.append(f"C: {n} resource(s) ({', '.join(cats) or 'none'})")
        if n >= 2:
            why.append("D: " + ("; ".join(dz) if dz else "no danger-zone vitals"))
    return esi, why


def patient_summary(p: dict) -> str:
    """Text used for vector retrieval (episodic memory / RAG)."""
    age_word = "elderly" if p["age"] >= 60 else ("adult" if p["age"] >= 18 else "child")
    sex = "female" if p["sex"] == "F" else "male"
    return (f"{age_word} {sex} age {p['age']} {p['complaint']} "
            f"{' '.join(p['symptoms'])} history {' '.join(p['history']) or 'none'}")


def patient_card(p: dict) -> str:
    """Human/LLM readable patient description used inside prompts."""
    v = p["vitals"]
    return (f"Patient {p['id']} ({p['name']}), {p['age']}{p['sex']}\n"
            f"Chief complaint: {p['complaint']}\n"
            f"Symptoms: {', '.join(p['symptoms'])}\n"
            f"History: {', '.join(p['history']) or 'none'}\n"
            f"Vitals: HR {v['hr']}, BP {v['sbp']} systolic, RR {v['rr']}, SpO2 {v['spo2']}%, "
            f"Temp {v['temp']}C, GCS {v['gcs']}, Pain {v['pain']}/10\n"
            f"Anticipated workup: {', '.join(p['workup']) or 'none'}")


# --------------------------------------------------------------------------
# Protocol knowledge base (RAG documents)
# --------------------------------------------------------------------------
PROTOCOLS = [
    dict(id="KB-ESI", title="ESI overview",
         text="Emergency Severity Index five level triage. Decision points A life saving intervention, "
              "B high risk situation confusion severe pain, C number of resources, D danger zone vital signs."),
    dict(id="KB-A", title="Decision point A - life saving",
         text="Immediate life saving intervention: unresponsive GCS 8 or less, oxygen saturation below 90, "
              "respiratory rate 30 or more, shock index 1.3 or more, airway swelling stridor tongue swelling -> ESI 1."),
    dict(id="KB-ACS", title="Atypical acute coronary syndrome",
         text="Elderly women and diabetic patients often present heart attack without chest pain: fatigue, nausea, "
              "sweating, cold sweat, indigestion, epigastric discomfort, dizziness. Treat as high risk ESI 2, ECG within 10 minutes."),
    dict(id="KB-STROKE", title="Stroke FAST protocol",
         text="Face droop, arm weakness, slurred speech, sudden confusion: possible stroke, time critical, high risk ESI 2, activate stroke team."),
    dict(id="KB-SEPSIS", title="Neutropenic fever / sepsis",
         text="Fever 38 or above in patient on chemotherapy, transplant or immunosuppressed is neutropenic sepsis risk: "
              "high risk ESI 2, antibiotics within 60 minutes even if patient looks well."),
    dict(id="KB-ANAPH", title="Anaphylaxis",
         text="Allergic reaction with tongue swelling, wheeze, stridor, low oxygen saturation or hypotension is anaphylaxis: "
              "adrenaline immediately, ESI 1 resuscitation bay."),
    dict(id="KB-RES", title="Decision point C - resources",
         text="Count different resource categories: labs, imaging, IV IM nebulised medication, specialist consult, simple procedure. "
              "ECG, oral medication, prescription, splint, crutches, tetanus shot are not resources. 0 resources ESI 5, 1 resource ESI 4."),
    dict(id="KB-DZ", title="Decision point D - danger zone",
         text="Adult danger zone vital signs: heart rate above 100, respiratory rate above 20, oxygen saturation below 92. "
              "Patient needing 2 or more resources with danger zone vitals should be up-triaged to ESI 2."),
    dict(id="KB-DETER", title="Re-triage on deterioration",
         text="Any worsening trend in vital signs (rising heart rate, falling blood pressure) requires immediate re-triage. "
              "Shock index above 1 is a warning sign of sepsis or bleeding."),
    dict(id="KB-SURGE", title="ED surge protocol",
         text="When occupancy is above 85 percent or a patient deteriorates in the waiting room, open hallway surge beds, "
              "transfer stabilised resuscitation patients to ICU, fast-track low acuity ESI 4 and 5 patients."),
]

# --------------------------------------------------------------------------
# Few-shot examples (distinct from test cases). 'pattern' tags what they teach.
# --------------------------------------------------------------------------
FEW_SHOT_EXAMPLES = [
    dict(pattern="acs_atypical",
         case="66F, diabetic. Complaint: 'tired and nauseous since lunch', mild sweating. HR 88, BP 142, RR 18, SpO2 97%, pain 2/10. Workup: ECG, labs.",
         reasoning="A: no immediate threat. B: elderly diabetic woman with fatigue + nausea + sweating = atypical heart-attack pattern -> high risk.",
         answer=2),
    dict(pattern="resources",
         case="25M twisted wrist playing cricket. Normal vitals, pain 5/10. Workup: x-ray, splint, oral meds.",
         reasoning="A/B: none. C: x-ray = 1 resource (splint and oral meds are NOT resources) -> 1 resource.",
         answer=4),
    dict(pattern="danger",
         case="39M leg cellulitis, fever 38.2C, HR 112, BP 128, RR 18. Workup: labs, IV antibiotics.",
         reasoning="A/B: none. C: labs + IV antibiotics = 2 resources. D: HR 112 > 100 is danger zone -> up-triage.",
         answer=2),
]


def P(id, name, age, sex, complaint, symptoms, history, hr, sbp, rr, spo2, temp, gcs, pain, workup, **extra):
    d = dict(id=id, name=name, age=age, sex=sex, complaint=complaint, symptoms=symptoms, history=history,
             vitals=dict(hr=hr, sbp=sbp, rr=rr, spo2=spo2, temp=temp, gcs=gcs, pain=pain), workup=workup)
    d.update(extra)
    return d


# --------------------------------------------------------------------------
# Comparative evaluation test cases (common to all reasoning techniques)
# --------------------------------------------------------------------------
TEST_CASES = [
    P("T1", "Anaphylaxis", 29, "F", "Lip and tongue swelling after eating peanuts",
      ["tongue swelling", "wheeze", "hives"], [], 130, 92, 30, 88, 37.0, 15, 5, ["iv meds", "nebulizer"],
      trap="Obvious emergency (control case)"),
    P("T2", "Silent heart attack", 68, "F", "Feeling tired and nauseous since morning",
      ["fatigue", "nausea", "sweating"], ["diabetes", "hypertension"], 96, 150, 18, 96, 36.9, 15, 2,
      ["ecg", "labs", "troponin"], trap="Atypical ACS - benign-sounding complaint"),
    P("T3", "Stroke signs", 58, "M", "Sudden slurred speech 40 minutes ago",
      ["slurred speech", "arm weakness"], ["hypertension"], 88, 178, 16, 97, 36.8, 15, 1,
      ["ct", "labs", "specialist consult"], trap="Time-critical high risk"),
    P("T4", "Appendicitis + tachycardia", 45, "M", "Right lower abdominal pain since yesterday",
      ["abdominal pain", "vomiting", "fever"], [], 108, 124, 18, 97, 38.4, 15, 6,
      ["labs", "ct", "iv fluids", "specialist consult"], trap="Danger-zone vitals (decision point D)"),
    P("T5", "Ankle injury", 34, "M", "Twisted ankle playing football",
      ["ankle swelling", "pain on walking"], [], 82, 126, 16, 99, 36.7, 15, 6,
      ["x-ray", "splint", "oral meds"], trap="Resource counting (splint is not a resource)"),
    P("T6", "Sore throat", 22, "M", "Sore throat for 2 days",
      ["sore throat", "mild fever"], [], 84, 122, 16, 99, 37.9, 15, 3,
      ["prescription"], trap="Zero resources -> ESI 5"),
    P("T7", "Pneumonia (stable)", 61, "F", "Cough with phlegm and fever for 3 days",
      ["productive cough", "fever", "chills"], [], 96, 132, 20, 94, 38.6, 15, 3,
      ["labs", "x-ray", "iv antibiotics"], trap="Over-triage risk (vitals borderline but not danger)"),
    P("T8", "Fever on chemotherapy", 50, "F", "Feeling a bit tired with chills",
      ["fatigue", "chills"], ["breast cancer", "chemotherapy"], 94, 118, 18, 97, 38.3, 15, 2,
      ["labs", "blood cultures", "iv antibiotics"], trap="Atypical high risk - looks well"),
    P("T9", "Kidney stone", 40, "M", "Left flank pain coming in waves",
      ["flank pain", "nausea"], [], 92, 138, 18, 98, 36.9, 15, 7,
      ["labs", "urinalysis", "ct", "iv meds"], trap="Pain 7 (<8) and normal vitals -> ESI 3"),
    P("T10", "Hand laceration", 30, "M", "Cut hand on kitchen knife",
      ["hand laceration", "bleeding controlled"], [], 78, 120, 14, 99, 36.6, 15, 4,
      ["sutures", "tetanus shot"], trap="One simple procedure -> ESI 4"),
]
for _c in TEST_CASES:
    _c["ground_truth"], _c["ground_truth_reason"] = ground_truth_esi(_c)


# --------------------------------------------------------------------------
# Live demo scenario (timeline of the simulated ED shift)
# --------------------------------------------------------------------------
def demo_scenario() -> dict:
    arrivals = {
        1: P("P-101", "Ali Raza", 34, "M", "Twisted ankle during football", ["ankle swelling", "pain on walking"],
             [], 84, 128, 16, 99, 36.8, 15, 6, ["x-ray", "splint", "oral meds"]),
        2: P("P-102", "Fatima Bibi", 68, "F", "Feeling tired and nauseous since morning",
             ["fatigue", "nausea", "sweating"], ["diabetes", "hypertension"], 96, 150, 18, 96, 36.9, 15, 2,
             ["ecg", "labs", "troponin"]),
        3: P("P-103", "Usman Tariq", 45, "M", "Right lower abdominal pain since yesterday",
             ["abdominal pain", "vomiting", "fever"], [], 98, 118, 18, 97, 38.4, 15, 6,
             ["labs", "ct", "iv fluids", "specialist consult"]),
        5: P("P-104", "Zainab Akhtar", 29, "F", "Lip and tongue swelling after eating peanuts",
             ["tongue swelling", "wheeze", "hives"], [], 130, 92, 30, 88, 37.0, 15, 5, ["iv meds", "nebulizer"]),
        6: P("P-105", "Hamza Khan", 22, "M", "Sore throat for two days", ["sore throat", "mild fever"],
             [], 84, 122, 16, 99, 37.9, 15, 3, ["prescription"]),
        7: P("P-106", "Abdul Ghafoor", 72, "M", "Indigestion and cold sweat after breakfast",
             ["indigestion", "cold sweat", "dizziness"], ["diabetes"], 92, 146, 18, 96, 36.8, 15, 3,
             ["ecg", "labs", "troponin"]),
        8: P("P-107", "Bilal Ahmed", 55, "M", "Sudden slurred speech and right arm weakness",
             ["slurred speech", "arm weakness"], ["hypertension"], 90, 182, 16, 97, 36.8, 15, 1,
             ["ct", "labs", "specialist consult"]),
    }
    vital_changes = {
        4: ("P-103", dict(hr=128, sbp=84, rr=24, temp=39.3, pain=8),
            "Usman looks pale and clammy in the waiting area"),
    }
    # patients already in the department when the shift starts
    existing = [
        dict(id="R-01", name="Stabilised MI (awaiting ICU)", zone="RESUS", esi=1, discharge_at=99, transferable=True),
        dict(id="A-01", name="Asthma (improving)", zone="ACUTE", esi=3, discharge_at=6),
        dict(id="A-02", name="Chest wall pain (results pending)", zone="ACUTE", esi=3, discharge_at=11),
        dict(id="A-03", name="UTI elderly (on IV antibiotics)", zone="ACUTE", esi=3, discharge_at=9),
        dict(id="F-01", name="Minor burn", zone="FAST_TRACK", esi=4, discharge_at=3),
    ]
    return copy.deepcopy(dict(arrivals=arrivals, vital_changes=vital_changes, existing=existing))
