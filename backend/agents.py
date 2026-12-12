"""
THE FIVE AGENTS
  Sentinel        - OBSERVATION: watches the ED, detects arrivals/deterioration, broadcasts
  Coordinator     - REASONING LOOP: prioritises work, requests triage & beds, gives feedback,
                    owns the stopping conditions
  Triage Agent    - assigns ESI with the selected REASONING technique, uses SHORT-TERM and
                    EPISODIC MEMORY, revises after REFLECTION feedback
  Safety Auditor  - REFLECTION: critiques triage decisions and returns feedback
  Resource Agent  - ACTION + ADAPTATION: ReAct-style bed planner, switches STANDARD/SURGE strategy
"""
from __future__ import annotations

from collections import deque

from . import knowledge as K
from .llm import Meter
from .memory import ShortTermMemory
from .reasoning import TECHNIQUES, Context, critique_once, revise_once, run_technique

REFLECTION_MAX_ROUNDS = 2
PLANNER_MAX_STEPS = 6


class BaseAgent:
    name = "Agent"
    role = ""
    icon = ""

    def __init__(self, rt):
        self.rt = rt
        self.stm = ShortTermMemory(8)
        self.inbox: deque = deque()

    # helpers ----------------------------------------------------------
    def log(self, kind, text, beats=0.7, **data):
        self.rt.hub.publish("log", tick=self.rt.tick, kind=kind, agent=self.name, text=text, data=data)
        self.rt.pacer.wait(beats)

    def activity(self, status):
        self.rt.hub.publish("agent", agent=self.name, status=status)

    def remember(self, kind, content):
        self.stm.add(kind, content, self.rt.tick)
        self.rt.hub.publish("memory", agent=self.name, stm=self.stm.to_list())

    def req(self, key):
        self.rt.hub.publish("requirement", key=key)

    def drain(self):
        msgs = list(self.inbox)
        self.inbox.clear()
        return msgs

    def handle_request(self, msg):
        return dict(summary="not supported")


# =====================================================================
class Sentinel(BaseAgent):
    name, role, icon = "Sentinel", "Monitor agent - observes the department", "eye"

    def __init__(self, rt):
        super().__init__(rt)
        self.known_vitals: dict = {}   # internal state (beliefs about patients)

    def observe(self, events):
        env, bus = self.rt.env, self.rt.bus
        self.activity("observing")
        self.log("OBSERVATION", f"Scanning department: occupancy {env.occupancy():.0%}, "
                                f"{len(env.waiting())} waiting, {len(events)} new event(s)", beats=0.5)
        self.req("observation")
        for ev in events:
            pid = ev["patient_id"]
            if ev["kind"] == "arrival":
                d = ev["data"]
                self.known_vitals[pid] = dict(d["vitals"])
                self.remember("vitals", dict(patient_id=pid, vitals=dict(d["vitals"])))
                self.log("OBSERVATION", f"New arrival {pid} {d['name']} ({d['age']}{d['sex']}): \"{d['complaint']}\"")
                bus.broadcast(self.name, "patient.arrived", dict(patient_id=pid, patient=d),
                              summary=f"{pid} {d['name']} arrived")
            elif ev["kind"] == "vitals":
                prev = self.stm.last_about(pid)
                old = prev["content"]["vitals"] if prev else self.known_vitals.get(pid, {})
                new = ev["vitals"]
                d_hr, d_sbp = new["hr"] - old.get("hr", new["hr"]), new["sbp"] - old.get("sbp", new["sbp"])
                trend = f"HR {old.get('hr')}->{new['hr']} ({d_hr:+d}), SBP {old.get('sbp')}->{new['sbp']} ({d_sbp:+d})"
                self.known_vitals[pid] = dict(new)
                self.remember("vitals", dict(patient_id=pid, vitals=dict(new)))
                self.log("OBSERVATION", f"Re-check of {pid}: {ev['note']}. Trend vs short-term memory: {trend}")
                if d_hr >= 15 or d_sbp <= -15:
                    self.log("OBSERVATION", f"Deterioration detected for {pid} -> raising alert", beats=0.4)
                    bus.broadcast(self.name, "alert.deterioration",
                                  dict(patient_id=pid, trend=trend, old=old, new=new, note=ev["note"]),
                                  summary=f"ALERT {pid} deteriorating ({trend})")
            elif ev["kind"] == "discharge":
                self.log("OBSERVATION", f"{pid} ({ev['name']}) left {ev['bed']} - bed is free")
                bus.broadcast(self.name, "bed.freed", dict(patient_id=pid, bed=ev["bed"]),
                              summary=f"{ev['bed']} freed")
        status = dict(occupancy=env.occupancy(), waiting=len(env.waiting()),
                      free={z: len(env.free_beds(z)) for z in ("RESUS", "ACUTE", "FAST_TRACK", "HALLWAY")})
        self.remember("status", dict(patient_id=None, **status))
        bus.broadcast(self.name, "ed.status", status, summary=f"ED status: occupancy {status['occupancy']:.0%}")
        self.rt.board.write(self.name, "ed_status", status, summary="update ED status board")
        self.activity("idle")


# =====================================================================
class Coordinator(BaseAgent):
    name, role, icon = "Coordinator", "Orchestrator - runs the decision loop", "hub"

    def step(self):
        rt, bus, env = self.rt, self.rt.bus, self.rt.env
        self.activity("planning")
        work = []
        for m in self.drain():
            c = m.content
            if m.topic == "patient.arrived":
                work.append(dict(kind="triage", pid=c["patient_id"], reason="new arrival", prio=2))
            elif m.topic == "alert.deterioration":
                pid = c["patient_id"]
                work.append(dict(kind="retriage", pid=pid, reason=f"deterioration ({c['trend']})", prio=0))
                if env.patients[pid]["location"] == "WAITING":
                    self.log("REASONING", f"{pid} deteriorated while sitting in the WAITING room - the earlier "
                                          f"placement decision was unsafe. Sending feedback to Resource Agent.")
                    bus.send(self.name, "Resource Agent", "feedback", "placement.feedback",
                             dict(patient_id=pid, problem="deteriorated in waiting room",
                                  esi=env.patients[pid]["esi"], occupancy=env.occupancy()),
                             summary=f"FEEDBACK: {pid} deteriorated in waiting room")
            elif m.topic == "ed.status":
                self.remember("status", dict(patient_id=None, **c))
        # patients already triaged but still waiting for a bed -> try again
        for pid in env.waiting():
            if env.patients[pid]["esi"] and not any(w["pid"] == pid for w in work):
                work.append(dict(kind="place", pid=pid, reason="still waiting for a bed", prio=1))
        if not work:
            self.log("LOOP", "No pending work this cycle", beats=0.3)
            self.activity("idle")
            return
        work.sort(key=lambda w: (w["prio"], env.patients[w["pid"]]["esi"] or 9))
        self.log("REASONING", "Work-list prioritised (deterioration > waiting > new): "
                 + ", ".join(f"{w['kind']} {w['pid']}" for w in work))
        for w in work:
            pid = w["pid"]
            p = env.patients[pid]
            if w["kind"] in ("triage", "retriage"):
                resp = bus.request(self.name, "Triage Agent", "triage",
                                   dict(patient_id=pid, patient=p["data"], reason=w["reason"]),
                                   summary=f"please {'re-' if w['kind'] == 'retriage' else ''}triage {pid}")
                p["esi"] = resp["esi"]
                p["status"] = "triaged"
                rt.board.write(self.name, f"triage/{pid}", resp["esi"], summary=f"{pid} = ESI {resp['esi']}")
                rt.push_state()
            old_loc = p["location"]
            resp = bus.request(self.name, "Resource Agent", "place", dict(patient_id=pid, esi=p["esi"]),
                               summary=f"find a bed for {pid} (ESI {p['esi']})")
            if w["kind"] == "retriage" and old_loc == "WAITING" and resp["location"] != "WAITING":
                rt.flags.setdefault("placement_fix", pid)
                self.req("improved_after_feedback")
                self.log("REASONING", f"Earlier sub-optimal decision corrected after feedback: {pid} moved from the "
                                      f"WAITING room to {resp['location']} (ESI {p['esi']}).")
            rt.board.write(self.name, f"location/{pid}", resp["location"], summary=f"{pid} -> {resp['location']}")
            rt.push_state()
        self.activity("idle")

    def should_stop(self):
        env = self.rt.env
        if self.rt.tick >= env.last_event_tick and not env.waiting():
            return True, ("all scheduled patients have arrived, been triaged and placed "
                          f"(tick {self.rt.tick} >= last scheduled event {env.last_event_tick}, waiting room empty)")
        if self.rt.tick >= self.rt.max_ticks:
            return True, f"safety limit reached: max {self.rt.max_ticks} ticks"
        return False, ""


# =====================================================================
class TriageAgent(BaseAgent):
    name, role, icon = "Triage Agent", "Assigns ESI urgency with LLM reasoning", "brain"

    def handle_request(self, msg):
        rt = self.rt
        c = msg.content
        pid, p = c["patient_id"], c["patient"]
        self.activity("reasoning")
        ctx = Context(episodic=rt.episodic, memory_enabled=True)

        # ---- SHORT-TERM MEMORY: previous assessment of this patient in this shift
        prev = self.stm.last_about(pid)
        if prev:
            pv, nv = prev["content"]["vitals"], p["vitals"]
            dhr, dsbp = nv["hr"] - pv["hr"], nv["sbp"] - pv["sbp"]
            ctx.trend_alert = dhr >= 15 or dsbp <= -15
            ctx.stm_note = (f"At tick {prev['tick']} this patient was ESI {prev['content']['esi']} with HR {pv['hr']}, "
                            f"SBP {pv['sbp']}. Now HR {nv['hr']}, SBP {nv['sbp']} (HR {dhr:+d}, SBP {dsbp:+d}) - "
                            f"{'DETERIORATING, re-assess urgently' if ctx.trend_alert else 'stable'}.")
            self.log("MEMORY", "Short-term memory recall: " + ctx.stm_note)
            self.req("memory_stm")

        # ---- EPISODIC MEMORY: similar past cases (vector retrieval)
        lessons = rt.episodic.retrieve(K.patient_summary(p), agent=self.name, min_sim=0.2)
        if lessons:
            ctx.lessons = lessons
            for l in lessons:
                self.log("MEMORY", f"Episodic memory recalled {l['id']} (similarity {l['similarity']}): {l['lesson']}")
        else:
            self.log("MEMORY", "Episodic memory: no similar past case found", beats=0.4)

        # ---- REASONING with the selected technique
        tech = rt.technique
        self.log("REASONING", f"Reasoning about {pid} with {TECHNIQUES[tech]}...", beats=0.5)
        res = run_technique(tech, rt.llm, p, ctx)
        rt.meter_add(res.meter)
        rt.hub.publish("reasoning", agent=self.name, patient_id=pid, name=p["name"], result=res.as_dict(p))
        rt.pacer.wait(1.2)
        self.log("REASONING", f"{TECHNIQUES[tech]} draft for {pid}: ESI {res.esi} "
                              f"({res.extra.get('reasoning_steps')} reasoning steps, {res.meter.calls} LLM call(s))")
        self.req("reasoning")
        if tech in ("react", "react_reflection"):
            self.req("react")
        if lessons and any(l["pattern"] in [h["id"] for h in K.high_risk_findings(p)] for l in lessons):
            if res.esi == K.ground_truth_esi(p)[0]:
                rt.flags.setdefault("episodic_influence", pid)
                self.log("MEMORY", f"Episodic memory used: the recalled lesson was injected into the prompt and "
                                   f"the decision follows it - correct ESI {res.esi} on the FIRST attempt, "
                                   f"no auditor correction needed.")
                self.req("memory_episodic")
        if ctx.trend_alert:
            self.log("ADAPTATION", f"Re-triage of {pid} driven by the short-term memory trend: ESI "
                                   f"{prev['content']['esi']} -> ESI {res.esi}")
            self.req("adaptation")
            if res.esi < prev["content"]["esi"]:
                rt.flags["stm_influence"] = pid
                self.req("improved_after_feedback")

        # ---- REFLECTION loop with the Safety Auditor (request-response)
        esi, initial, rounds, first_issues = res.esi, res.esi, 0, None
        m = Meter()
        while True:
            audit = rt.bus.request(self.name, "Safety Auditor", "audit", dict(patient_id=pid, patient=p, esi=esi),
                                   summary=f"please audit {pid}: ESI {esi}")
            if audit["verdict"] == "APPROVE":
                self.log("REFLECTION", f"Auditor approved ESI {esi} for {pid} (loop stop: approved, round {rounds + 1})")
                break
            if rounds >= REFLECTION_MAX_ROUNDS:
                self.log("REFLECTION", f"Stopping reflection loop: max {REFLECTION_MAX_ROUNDS} rounds reached")
                break
            first_issues = first_issues or audit["issues"]
            self.activity("revising")
            new, text = revise_once(rt.llm, p, esi, audit["issues"], ctx, m)
            self.log("REFLECTION", f"Revising with auditor feedback: ESI {esi} -> ESI {new}. \"{text[:140]}\"")
            rt.hub.publish("reflection", patient_id=pid, before=esi, after=new, issues=audit["issues"], text=text)
            rounds += 1
            if new == esi:
                self.log("REFLECTION", f"Stopping reflection loop: the revision kept ESI {esi} (converged)")
                break
            esi = new
        rt.meter_add(m)
        self.req("reflection")

        if esi != initial:
            self.req("improved_after_feedback")
            rt.flags.setdefault("reflection_fix", pid)
            issue = first_issues[0] if first_issues else dict(flag="other", text="")
            hr = K.high_risk_findings(p)
            pattern = hr[0]["id"] if issue["flag"] == "high_risk" and hr else issue["flag"]
            lesson = (f"{p['age']}{p['sex']} '{p['complaint']}' ({', '.join(p['history']) or 'no history'}) was first "
                      f"triaged ESI {initial} but the Safety Auditor corrected it to ESI {esi}: {issue['text']} "
                      + ("Elderly or diabetic patients with vague symptoms (fatigue, nausea, sweating, indigestion, "
                         "dizziness) can be a silent heart attack." if pattern == "acs_atypical" else ""))
            ep = rt.episodic.store(self.name, K.patient_summary(p), lesson.strip(), pattern,
                                   dict(patient_id=pid, initial=initial, final=esi), rt.session)
            self.log("MEMORY", f"Stored new episode {ep['id']} in episodic memory: lesson about '{pattern}'")
            rt.hub.publish("episodic", episodes=rt.episodic.all())
            self.req("memory_store")

        else:
            hr = K.high_risk_findings(p)
            known = {e["pattern"] for e in rt.episodic.all() if e["agent"] == self.name}
            if hr and esi == 2 and hr[0]["id"] not in known:
                lesson = (f"{p['age']}{p['sex']} '{p['complaint']}' ({', '.join(p['history']) or 'no history'}) was "
                          f"confirmed ESI 2 by the Safety Auditor: {hr[0]['desc']}. "
                          + ("Elderly or diabetic patients with vague symptoms (fatigue, nausea, sweating, indigestion, "
                             "dizziness) can be a silent heart attack." if hr[0]["id"] == "acs_atypical" else ""))
                ep = rt.episodic.store(self.name, K.patient_summary(p), lesson.strip(), hr[0]["id"],
                                       dict(patient_id=pid, initial=initial, final=esi), rt.session)
                self.log("MEMORY", f"Stored episode {ep['id']} in episodic memory: confirmed high-risk pattern "
                                   f"'{hr[0]['id']}' for future similar patients")
                rt.hub.publish("episodic", episodes=rt.episodic.all())
                self.req("memory_store")

        self.remember("assessment", dict(patient_id=pid, vitals=dict(p["vitals"]), esi=esi))
        self.activity("idle")
        return dict(esi=esi, initial_esi=initial, rounds=rounds,
                    summary=f"{pid} -> ESI {esi}" + (f" (revised from {initial})" if esi != initial else ""))


# =====================================================================
class SafetyAuditor(BaseAgent):
    name, role, icon = "Safety Auditor", "Reflection agent - critiques decisions", "shield"

    def handle_request(self, msg):
        c = msg.content
        self.activity("auditing")
        m = Meter()
        verdict, issues, text = critique_once(self.rt.llm, c["patient"], c["esi"], m, self.name, use_llm=False)
        self.rt.meter_add(m)
        if verdict == "APPROVE":
            self.log("REFLECTION", f"Audit of {c['patient_id']} ESI {c['esi']}: no weaknesses found -> APPROVE")
        else:
            self.log("REFLECTION", f"Audit of {c['patient_id']} ESI {c['esi']}: weakness detected -> REVISE. "
                     + " ".join(i["text"] for i in issues))
        self.remember("audit", dict(patient_id=c["patient_id"], esi=c["esi"], verdict=verdict))
        self.activity("idle")
        return dict(verdict=verdict, issues=issues, critique=text,
                    summary=f"{verdict}" + (f": {issues[0]['flag']}" if issues else ""))


# =====================================================================
class ResourceAgent(BaseAgent):
    name, role, icon = "Resource Agent", "Bed manager - ReAct planner that adapts", "bed"
    ZONE_FOR = {1: "RESUS", 2: "ACUTE", 3: "ACUTE", 4: "FAST_TRACK", 5: "FAST_TRACK"}

    def __init__(self, rt):
        super().__init__(rt)
        self.strategy = "STANDARD"
        self.surge_threshold = 0.85
        self.lessons = []

    def session_start(self):
        self.lessons = self.rt.episodic.retrieve("bed placement waiting room deteriorated acute full surge hallway",
                                                 agent=self.name, min_sim=0.05)
        if self.lessons:
            self.surge_threshold = 0.75
            self.log("MEMORY", f"Recalled {len(self.lessons)} lesson(s) from a previous shift: "
                               f"\"{self.lessons[0]['lesson']}\" -> lowering surge threshold to 75%")
        self.rt.hub.publish("strategy", strategy=self.strategy, threshold=self.surge_threshold)

    def set_strategy(self, s, why):
        if s == self.strategy:
            return
        old, self.strategy = self.strategy, s
        if s == "SURGE":
            self.rt.env.open_hallway()
        self.log("ADAPTATION", f"Strategy changed {old} -> {s}: {why}", beats=1.0)
        self.rt.hub.publish("strategy", strategy=s, threshold=self.surge_threshold)
        self.req("adaptation")
        self.rt.push_state()

    def step(self):
        """Process observations/feedback received since the last cycle and adapt."""
        for m in self.drain():
            if m.topic == "ed.status":
                self.remember("occupancy", dict(patient_id=None, occupancy=m.content["occupancy"],
                                                waiting=m.content["waiting"]))
            elif m.topic == "placement.feedback":
                c = m.content
                self.log("ADAPTATION", f"Feedback received: {c['patient_id']} {c['problem']} "
                                       f"(occupancy {c['occupancy']:.0%}). My STANDARD policy left an ESI "
                                       f"{c['esi']} patient in the waiting room.")
                self.set_strategy("SURGE", "open hallway surge beds so no ESI 1-3 patient waits unmonitored")
                ep = self.rt.episodic.store(
                    self.name, "bed placement waiting room deteriorated acute full",
                    "When ACUTE is full, never leave an ESI 1-3 patient in the waiting room: open hallway surge "
                    "beds early (patient deteriorated in waiting room).", "surge_early",
                    dict(patient_id=c["patient_id"]), self.rt.session)
                self.log("MEMORY", f"Stored episode {ep['id']}: lesson 'open surge beds early'")
                self.rt.hub.publish("episodic", episodes=self.rt.episodic.all())
                self.req("memory_store")
        readings = [i["content"]["occupancy"] for i in self.stm.recent("occupancy", 2)]
        if self.strategy == "STANDARD" and len(readings) == 2 and min(readings) >= self.surge_threshold:
            self.set_strategy("SURGE", f"occupancy {readings} stayed >= {self.surge_threshold:.0%} "
                                       f"for 2 observations (short-term memory)")
        elif self.strategy == "SURGE" and readings and readings[-1] < 0.5 and not self.rt.env.waiting():
            self.set_strategy("STANDARD", "occupancy fell below 50% and the waiting room is empty")

    # ----------------------------------------------------- ReAct planner
    def handle_request(self, msg):
        self.step()  # read any feedback that arrived just before this request
        pid, esi = msg.content["patient_id"], msg.content["esi"]
        env = self.rt.env
        self.activity("planning")
        target = self.ZONE_FOR[esi]
        cur_zone = env.zone_of(pid)
        loc, n, stop = None, 0, ""

        def cycle(thought, action, obs):
            nonlocal n
            n += 1
            self.log("ACTION", f"[ReAct {n}] Thought: {thought} | Action: {action} | Observation: {obs}", beats=0.6)

        if cur_zone == target:
            cycle(f"{pid} is already in {target}, which matches ESI {esi}", "keep_bed()", "no move needed")
            loc, stop = env.patients[pid]["location"], "already in correct zone"
        while loc is None and n < PLANNER_MAX_STEPS:
            free = env.free_beds(target)
            cycle(f"ESI {esi} belongs in {target}", f"find_free_bed[{target}]",
                  f"{len(free)} free" + (f": {free[0]['id']}" if free else ""))
            if free:
                loc, stop = free[0]["id"], "free bed found"
                break
            if esi == 1:
                movable = [b for b in env.beds if b["zone"] == "RESUS" and b["occupant"]
                           and env.patients[b["occupant"]].get("transferable")]
                cycle("RESUS is full; a stabilised patient could go to ICU", "find_transferable[RESUS]",
                      movable[0]["occupant"] if movable else "none")
                if movable:
                    o = movable[0]["occupant"]
                    env.transfer_icu(o)
                    cycle(f"Transfer {o} to ICU to free a resuscitation bay", f"transfer_icu[{o}]",
                          f"{movable[0]['id']} is now free")
                    self.req("adaptation")
                    continue
                target = "ACUTE"
                continue
            if esi == 2 and self.strategy == "SURGE":
                cands = [b for b in env.beds if b["zone"] == "ACUTE" and b["occupant"]
                         and (env.patients[b["occupant"]]["esi"] or 3) >= 3]
                hall = env.free_beds("HALLWAY")
                cycle("ACUTE is full; in SURGE mode I may move a stable ESI 3 patient to a hallway bed",
                      "find_lowest_acuity[ACUTE]", cands[0]["occupant"] if cands and hall else "not possible")
                if cands and hall:
                    o = cands[0]["occupant"]
                    env.place(o, hall[0]["id"])
                    cycle(f"Move {o} to {hall[0]['id']}", f"move[{o} -> {hall[0]['id']}]", f"{cands[0]['id']} is free")
                    continue
                if env.free_beds("RESUS"):
                    target = "RESUS"
                    continue
            if esi <= 3:
                if self.strategy == "SURGE" and env.free_beds("HALLWAY"):
                    target = "HALLWAY"
                    continue
                if self.lessons and env.free_beds("HALLWAY") is not None:
                    self.log("MEMORY", "Episodic lesson applies: 'never leave ESI 1-3 in the waiting room when "
                                       "ACUTE is full' -> changing decision", beats=0.8)
                    self.req("memory_episodic")
                    self.rt.flags["resource_memory"] = pid
                    self.set_strategy("SURGE", "episodic memory from a previous shift")
                    continue
            cycle(f"No suitable bed under the {self.strategy} policy", "assign[WAITING]",
                  "patient waits in the waiting room")
            loc, stop = "WAITING", f"no bed available under {self.strategy} policy"
        if loc is None:
            loc, stop = "WAITING", f"planner step limit ({PLANNER_MAX_STEPS}) reached"
        if loc != env.patients[pid]["location"]:
            env.place(pid, loc)
        p = env.patients[pid]
        if esi >= 4 and loc != "WAITING":
            p["discharge_at"] = self.rt.tick + (2 if self.strategy == "SURGE" else 3)
        self.log("ACTION", f"Placed {pid} (ESI {esi}) in {loc} - planner stopped: {stop}")
        self.req("react")
        self.remember("placement", dict(patient_id=pid, esi=esi, location=loc))
        self.activity("idle")
        return dict(location=loc, summary=f"{pid} -> {loc}")
