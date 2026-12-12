"""
MAS RUNTIME - the main iterative decision loop of the live demonstration.

Purpose  : advance the ED shift one tick at a time and let the agents observe, communicate,
           reason, act, adapt, remember and reflect.
Workflow : each tick  ->  Environment.advance  ->  Sentinel.observe (broadcast)
                      ->  Resource Agent.step (adapt to observations / feedback)
                      ->  Coordinator.step (request triage -> reflection loop -> request bed)
                      ->  stopping-condition check
Stopping : (1) every scheduled patient has arrived and nobody is left in the waiting room,
           (2) safety limit MAX_TICKS, (3) the user presses Stop.
"""
from __future__ import annotations

import time
import uuid

from . import knowledge as K
from .agents import Coordinator, ResourceAgent, SafetyAuditor, Sentinel, TriageAgent
from .communication import Blackboard, MessageBus
from .environment import Hospital
from .events import Pacer, StopDemo
from .llm import Meter
from .reasoning import TECHNIQUES

MAX_TICKS = 15


class MASRuntime:
    def __init__(self, hub, llm, episodic, technique="cot", speed=1.0, fresh_memory=True):
        self.hub, self.llm, self.episodic = hub, llm, episodic
        self.technique = technique if technique in TECHNIQUES else "cot"
        self.pacer = Pacer(speed)
        self.tick = 0
        self.max_ticks = MAX_TICKS
        self.session = "S-" + uuid.uuid4().hex[:5].upper()
        self.flags = {}
        self.meter = Meter()
        self.status = "ready"
        self.stop_reason = ""
        if fresh_memory:
            episodic.reset()
        self.env = Hospital(K.demo_scenario())
        self.bus = MessageBus(hub, self)
        self.board = Blackboard(self.bus)
        self.sentinel, self.coordinator = Sentinel(self), Coordinator(self)
        self.triage, self.auditor, self.resource = TriageAgent(self), SafetyAuditor(self), ResourceAgent(self)
        for a in self.agents:
            self.bus.register(a)
        for topic in ("patient.arrived", "alert.deterioration", "bed.freed", "ed.status"):
            self.bus.subscribe("Coordinator", topic)
        for topic in ("ed.status", "alert.deterioration"):
            self.bus.subscribe("Resource Agent", topic)

    @property
    def agents(self):
        return [self.sentinel, self.coordinator, self.triage, self.auditor, self.resource]

    def meter_add(self, m: Meter):
        self.meter.calls += m.calls
        self.meter.tokens_in += m.tokens_in
        self.meter.tokens_out += m.tokens_out
        self.meter.latency += m.latency

    def snapshot(self):
        return dict(status=self.status, tick=self.tick, max_ticks=self.max_ticks, technique=self.technique,
                    technique_name=TECHNIQUES[self.technique], session=self.session, env=self.env.snapshot(),
                    strategy=self.resource.strategy, surge_threshold=self.resource.surge_threshold,
                    blackboard=self.board.data, usage=self.meter.as_dict(), messages=self.bus.count,
                    stop_reason=self.stop_reason, llm=self.llm.describe(), fallbacks=self.llm.fallbacks, budget=self.llm.budget(), flags=self.flags,
                    agents=[dict(name=a.name, role=a.role, icon=a.icon, stm=a.stm.to_list()) for a in self.agents])

    def push_state(self):
        self.hub.publish("state", state=self.snapshot())

    def _status(self, s):
        self.status = s
        self.hub.publish("demo_status", status=s, tick=self.tick, stop_reason=self.stop_reason)

    def log(self, kind, text, beats=0.6):
        self.hub.publish("log", tick=self.tick, kind=kind, agent="Runtime", text=text, data={})
        self.pacer.wait(beats)

    def run(self):
        path = self.hub.start_log(f"demo_{self.session}")
        self._status("running")
        t0 = time.time()
        try:
            self.log("LOOP", f"Shift started (session {self.session}). Brain: {self.llm.describe()}. "
                             f"Triage technique: {TECHNIQUES[self.technique]}.")
            self.log("LOOP", f"Main loop stopping conditions: all scheduled patients placed and waiting room empty "
                             f"| max {self.max_ticks} ticks | user stop")
            self.push_state()
            self.resource.session_start()
            while True:
                self.tick += 1
                self.hub.publish("tick", tick=self.tick)
                self.log("LOOP", f"===== Tick {self.tick} =====", beats=0.4)
                self.hub.publish("requirement", key="loops")
                events = self.env.advance(self.tick)
                self.push_state()
                self.sentinel.observe(events)
                self.resource.step()
                self.coordinator.step()
                self.push_state()
                stop, why = self.coordinator.should_stop()
                if stop:
                    self.stop_reason = why
                    self.log("LOOP", f"Main loop STOPPED: {why}")
                    break
                self.pacer.tick_boundary()
            self._summary(time.time() - t0)
            self._status("finished")
        except StopDemo:
            self.stop_reason = "stopped by user"
            self.hub.publish("log", tick=self.tick, kind="LOOP", agent="Runtime", text="Main loop STOPPED by user", data={})
            self._status("stopped")
        except Exception as e:  # never leave the GUI hanging
            import traceback
            traceback.print_exc()
            self.stop_reason = f"error: {e}"
            self.hub.publish("log", tick=self.tick, kind="SYSTEM", agent="Runtime", text=f"ERROR: {e}", data={})
            self._status("error")
        finally:
            self.push_state()
            self.hub.close_log()
        return path

    def _summary(self, secs):
        env = self.env.snapshot()
        new = [p for p in env["patients"].values() if not p["existing"]]
        correct = sum(1 for p in new if p["esi"] == p["truth"])
        u = self.meter.as_dict()
        self.log("SYSTEM", f"Shift summary: {len(new)} patients triaged, {correct}/{len(new)} final ESI correct, "
                           f"{sum(self.bus.count.values())} messages exchanged, {u['calls']} LLM calls, "
                           f"{u['tokens']} tokens, {secs:.1f}s wall time.", beats=0.3)
        f = self.flags
        if self.llm.fallbacks:
            self.log("SYSTEM", f"NOTE: {self.llm.fallbacks} LLM call(s) were answered by the offline simulated LLM "
                               f"({self.llm.last_error[:120]})", beats=0.2)
        if f.get("placement_fix"):
            self.log("SYSTEM", f"Improved after feedback (placement): {f['placement_fix']} moved out of the waiting room",
                     beats=0.2)
        if f.get("reflection_fix"):
            self.log("SYSTEM", f"Improved after feedback (reflection): {f['reflection_fix']}", beats=0.2)
        if f.get("stm_influence"):
            self.log("SYSTEM", f"Short-term memory changed a later decision: {f['stm_influence']} re-triaged", beats=0.2)
        if f.get("episodic_influence"):
            self.log("SYSTEM", f"Episodic memory changed a later decision: {f['episodic_influence']}", beats=0.2)
        if f.get("resource_memory"):
            self.log("SYSTEM", f"Episodic memory (previous shift) changed a bed decision: {f['resource_memory']}",
                     beats=0.2)
