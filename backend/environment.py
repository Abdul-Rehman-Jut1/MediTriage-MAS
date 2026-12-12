"""
ENVIRONMENT - a simulated Emergency Department shift.
Agents can only learn about it by OBSERVING (Sentinel) or by using actions (Resource Agent).
"""
from __future__ import annotations

import copy

from . import knowledge as K

ZONES = {"RESUS": 2, "ACUTE": 4, "FAST_TRACK": 3, "HALLWAY": 2}
CORE_ZONES = ("RESUS", "ACUTE", "FAST_TRACK")


class Hospital:
    def __init__(self, scenario: dict):
        self.sc = scenario
        self.tick = 0
        self.hallway_open = False
        self.beds = [dict(id=f"{z}-{i + 1}", zone=z, occupant=None) for z, n in ZONES.items() for i in range(n)]
        self.patients: dict[str, dict] = {}
        self.icu: list[str] = []
        self.discharged: list[str] = []
        for e in scenario["existing"]:
            pid = e["id"]
            self.patients[pid] = dict(id=pid, name=e["name"], esi=e["esi"], status="in bed", location=None,
                                      discharge_at=e["discharge_at"], transferable=e.get("transferable", False),
                                      existing=True, vitals_history=[])
            bed = self.free_beds(e["zone"])[0]
            self._put(pid, bed["id"])
        self.last_event_tick = max(list(scenario["arrivals"]) + list(scenario["vital_changes"]))

    # ------------------------------------------------------------- queries
    def bed(self, bed_id):
        return next(b for b in self.beds if b["id"] == bed_id)

    def free_beds(self, zone):
        if zone == "HALLWAY" and not self.hallway_open:
            return []
        return [b for b in self.beds if b["zone"] == zone and b["occupant"] is None]

    def zone_of(self, pid):
        loc = self.patients[pid]["location"]
        return self.bed(loc)["zone"] if loc and loc not in ("WAITING", "ICU", "HOME") else loc

    def occupancy(self) -> float:
        core = [b for b in self.beds if b["zone"] in CORE_ZONES]
        return round(sum(1 for b in core if b["occupant"]) / len(core), 2)

    def waiting(self):
        return [pid for pid, p in self.patients.items() if p["location"] == "WAITING"]

    # ------------------------------------------------------------- actions
    def _put(self, pid, loc):
        old = self.patients[pid]["location"]
        if old and old not in ("WAITING", "ICU", "HOME"):
            self.bed(old)["occupant"] = None
        if loc not in ("WAITING", "ICU", "HOME"):
            b = self.bed(loc)
            assert b["occupant"] is None, f"{loc} occupied"
            b["occupant"] = pid
        self.patients[pid]["location"] = loc

    def place(self, pid, loc):
        self._put(pid, loc)
        self.patients[pid]["status"] = "waiting" if loc == "WAITING" else "in bed"

    def transfer_icu(self, pid):
        self._put(pid, "ICU")
        self.patients[pid]["status"] = "transferred to ICU"
        self.icu.append(pid)

    def open_hallway(self):
        self.hallway_open = True

    # ------------------------------------------------------------- dynamics
    def advance(self, tick: int) -> list[dict]:
        """Moves the world forward one step and returns raw events (what CAN be observed)."""
        self.tick = tick
        events = []
        for pid, p in list(self.patients.items()):
            if p["location"] not in (None, "ICU", "HOME", "WAITING") and p.get("discharge_at", 99) <= tick:
                bed = p["location"]
                self._put(pid, "HOME")
                p["status"] = "discharged"
                self.discharged.append(pid)
                events.append(dict(kind="discharge", patient_id=pid, name=p["name"], bed=bed))
        if tick in self.sc["vital_changes"]:
            pid, newv, note = self.sc["vital_changes"][tick]
            p = self.patients[pid]
            p["vitals_history"].append(copy.deepcopy(p["data"]["vitals"]))
            p["data"]["vitals"].update(newv)
            events.append(dict(kind="vitals", patient_id=pid, name=p["name"], vitals=dict(p["data"]["vitals"]),
                               note=note))
        if tick in self.sc["arrivals"]:
            d = self.sc["arrivals"][tick]
            self.patients[d["id"]] = dict(id=d["id"], name=d["name"], esi=None, status="arrived",
                                          location="WAITING", data=d, existing=False, vitals_history=[],
                                          arrived=tick, discharge_at=99)
            events.append(dict(kind="arrival", patient_id=d["id"], name=d["name"], data=copy.deepcopy(d)))
        return events

    def snapshot(self) -> dict:
        pats = {}
        for pid, p in self.patients.items():
            d = p.get("data")
            pats[pid] = dict(id=pid, name=p["name"], esi=p["esi"], status=p["status"], location=p["location"],
                             existing=p["existing"], complaint=d["complaint"] if d else p["name"],
                             age=d["age"] if d else None, sex=d["sex"] if d else None,
                             vitals=d["vitals"] if d else None, truth=K.ground_truth_esi(d)[0] if d else p["esi"])
        return dict(tick=self.tick, beds=self.beds, patients=pats, hallway_open=self.hallway_open,
                    occupancy=self.occupancy(), waiting=self.waiting(), icu=self.icu, discharged=self.discharged)
