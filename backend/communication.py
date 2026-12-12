"""
AGENT COMMUNICATION - four mechanisms
  1. Direct messaging     bus.send(...)       point-to-point into one agent's inbox
  2. Broadcast            bus.broadcast(...)  publish/subscribe on a topic to all subscribers
  3. Request-Response     bus.request(...)    synchronous call, correlated reply (reply_to id)
  4. Shared state         Blackboard          common data store every agent can read/write
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field

_ids = itertools.count(1)


@dataclass
class Message:
    mechanism: str
    sender: str
    recipient: str
    performative: str      # inform | request | response | alert | feedback
    topic: str
    content: dict
    reply_to: int | None = None
    id: int = field(default_factory=lambda: next(_ids))


class MessageBus:
    def __init__(self, hub, clock):
        self.hub = hub
        self.clock = clock          # object with .tick and .pacer
        self.agents = {}
        self.subs: dict[str, set] = {}
        self.count = {"direct": 0, "broadcast": 0, "request-response": 0, "shared-state": 0}

    def register(self, agent):
        self.agents[agent.name] = agent

    def subscribe(self, agent_name: str, topic: str):
        self.subs.setdefault(topic, set()).add(agent_name)

    def _emit(self, msg: Message, summary: str, recipients=None):
        self.count[msg.mechanism] = self.count.get(msg.mechanism, 0) + 1
        self.hub.publish("message", tick=self.clock.tick, id=msg.id, mechanism=msg.mechanism, sender=msg.sender,
                         recipient=msg.recipient, recipients=recipients or [msg.recipient],
                         performative=msg.performative, topic=msg.topic, summary=summary, reply_to=msg.reply_to)
        self.hub.publish("requirement", key={"direct": "comm_direct", "broadcast": "comm_broadcast",
                                             "request-response": "comm_request",
                                             "shared-state": "comm_shared"}[msg.mechanism])

    # 1 ---------------------------------------------------------------
    def send(self, sender, recipient, performative, topic, content, summary=""):
        msg = Message("direct", sender, recipient, performative, topic, content)
        self.agents[recipient].inbox.append(msg)
        self._emit(msg, summary or topic)
        self.clock.pacer.wait(0.8)
        return msg

    # 2 ---------------------------------------------------------------
    def broadcast(self, sender, topic, content, summary=""):
        rec = sorted(n for n in self.subs.get(topic, set()) if n != sender)
        msg = Message("broadcast", sender, "*", "inform" if "alert" not in topic else "alert", topic, content)
        for r in rec:
            self.agents[r].inbox.append(msg)
        self._emit(msg, summary or topic, recipients=rec)
        self.clock.pacer.wait(0.8)
        return msg

    # 3 ---------------------------------------------------------------
    def request(self, sender, recipient, topic, content, summary=""):
        req = Message("request-response", sender, recipient, "request", topic, content)
        self._emit(req, summary or f"request: {topic}")
        self.clock.pacer.wait(0.6)
        reply_content = self.agents[recipient].handle_request(req)
        rep = Message("request-response", recipient, sender, "response", topic, reply_content, reply_to=req.id)
        self._emit(rep, reply_content.get("summary", f"response: {topic}"))
        self.clock.pacer.wait(0.6)
        return reply_content


class Blackboard:
    """4. Shared state: the ED status board."""

    def __init__(self, bus: MessageBus):
        self.bus = bus
        self.data: dict = {}

    def write(self, agent: str, key: str, value, summary=""):
        self.data[key] = value
        msg = Message("shared-state", agent, "Blackboard", "inform", key, {"value": value})
        self.bus._emit(msg, summary or f"write {key}")
        self.bus.clock.pacer.wait(0.4)

    def read(self, key, default=None):
        return self.data.get(key, default)
