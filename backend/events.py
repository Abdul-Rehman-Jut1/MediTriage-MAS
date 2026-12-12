"""Event hub (feeds the GUI over Server-Sent Events + writes execution logs) and the demo pacer."""
from __future__ import annotations

import json
import os
import queue
import threading
import time
from collections import deque


class EventHub:
    def __init__(self, log_dir: str):
        self.log_dir = log_dir
        os.makedirs(log_dir, exist_ok=True)
        self.subscribers: list[queue.Queue] = []
        self.history: deque = deque(maxlen=4000)
        self.lock = threading.Lock()
        self.seq = 0
        self.log_file = None
        self.json_file = None

    def start_log(self, name: str):
        self.close_log()
        stamp = time.strftime("%Y%m%d_%H%M%S")
        base = os.path.join(self.log_dir, f"{name}_{stamp}")
        self.log_file = open(base + ".log", "w", encoding="utf-8")
        self.json_file = open(base + ".jsonl", "w", encoding="utf-8")
        return base + ".log"

    def close_log(self):
        for f in (self.log_file, self.json_file):
            if f:
                f.close()
        self.log_file = self.json_file = None

    def publish(self, etype: str, **data):
        with self.lock:
            self.seq += 1
            ev = dict(seq=self.seq, type=etype, ts=time.strftime("%H:%M:%S"), **data)
            if etype not in ("state",):
                self.history.append(ev)
            subs = list(self.subscribers)
            if self.log_file and etype in ("log", "message"):
                self._write(ev)
        for q in subs:
            try:
                q.put_nowait(ev)
            except queue.Full:
                pass
        return ev

    def _write(self, ev):
        if ev["type"] == "log":
            line = f"[{ev['ts']}] t={ev.get('tick', '-'):>2} {ev['kind']:<13} {ev['agent']:<16} {ev['text']}"
        else:
            line = (f"[{ev['ts']}] t={ev.get('tick', '-'):>2} {'MESSAGE':<13} {ev['mechanism'].upper():<16} "
                    f"{ev['sender']} -> {ev['recipient']} [{ev['performative']}/{ev['topic']}] {ev['summary']}")
        self.log_file.write(line + "\n")
        self.log_file.flush()
        self.json_file.write(json.dumps(ev, default=str) + "\n")
        self.json_file.flush()

    def subscribe(self) -> queue.Queue:
        q = queue.Queue(maxsize=5000)
        with self.lock:
            self.subscribers.append(q)
        return q

    def unsubscribe(self, q):
        with self.lock:
            if q in self.subscribers:
                self.subscribers.remove(q)

    def clear_history(self):
        with self.lock:
            self.history.clear()


class StopDemo(Exception):
    pass


class Pacer:
    """Controls demo speed, pause/resume, single-step and stop."""

    def __init__(self, speed: float = 1.0, beat: float = 0.55):
        self.speed = speed
        self.beat = beat
        self.running = threading.Event()
        self.running.set()
        self.stopped = False
        self.step_mode = False

    def wait(self, beats: float = 1.0):
        end = time.time() + beats * self.beat / max(self.speed, 0.05)
        while True:
            if self.stopped:
                raise StopDemo()
            if not self.running.is_set():
                self.running.wait(0.1)
                end = time.time() + 0.05
                continue
            left = end - time.time()
            if left <= 0:
                return
            time.sleep(min(left, 0.05))

    def tick_boundary(self):
        """Called after every loop iteration: in step mode the loop pauses here."""
        if self.step_mode:
            self.running.clear()
        self.wait(0)

    def pause(self):
        self.running.clear()

    def resume(self):
        self.step_mode = False
        self.running.set()

    def step(self):
        self.step_mode = True
        self.running.set()

    def stop(self):
        self.stopped = True
        self.running.set()
