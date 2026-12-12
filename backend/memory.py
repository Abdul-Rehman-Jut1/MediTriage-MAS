"""
MEMORY MECHANISMS
-----------------
* VectorIndex      - tiny TF-IDF "vector database" (cosine similarity). Pure Python.
* ShortTermMemory  - per-agent sliding window (working memory of the current shift).
* EpisodicMemory   - persistent session/episodic memory of past cases + lessons,
                     retrieved by vector similarity (RAG over the agent's own experience).
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
import time
import uuid
from collections import Counter, deque

_STOP = {"the", "a", "an", "and", "or", "of", "to", "in", "on", "with", "for", "is", "since", "after",
         "age", "history", "none", "patient", "be", "as", "at", "by", "it", "this", "that", "are"}


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    out = []
    for w in words:
        if w in _STOP or len(w) < 2:
            continue
        for suf in ("ing", "ed", "es", "s"):          # very small stemmer
            if len(w) > 5 and w.endswith(suf):
                w = w[: -len(suf)]
                break
        out.append(w)
    return out


class VectorIndex:
    """TF-IDF embeddings + cosine similarity. Acts as the system's vector database."""

    def __init__(self):
        self.docs: list[dict] = []
        self._df: Counter = Counter()

    def add(self, doc_id: str, text: str, payload: dict | None = None):
        toks = tokenize(text)
        self.docs.append(dict(id=doc_id, text=text, tf=Counter(toks), payload=payload or {}))
        for t in set(toks):
            self._df[t] += 1

    def _vec(self, tf: Counter) -> dict:
        n = max(len(self.docs), 1)
        return {t: (1 + math.log(c)) * (math.log((n + 1) / (self._df.get(t, 0) + 1)) + 1) for t, c in tf.items()}

    @staticmethod
    def _cos(a: dict, b: dict) -> float:
        dot = sum(v * b.get(k, 0.0) for k, v in a.items())
        na = math.sqrt(sum(v * v for v in a.values()))
        nb = math.sqrt(sum(v * v for v in b.values()))
        return dot / (na * nb) if na and nb else 0.0

    def search(self, query: str, k: int = 3, min_sim: float = 0.0) -> list[dict]:
        q = self._vec(Counter(tokenize(query)))
        scored = []
        for d in self.docs:
            s = self._cos(q, self._vec(d["tf"]))
            if s >= min_sim:
                scored.append(dict(id=d["id"], score=round(s, 3), text=d["text"], payload=d["payload"]))
        scored.sort(key=lambda x: -x["score"])
        return scored[:k]


class ShortTermMemory:
    """Sliding-window working memory. Oldest items are forgotten when capacity is reached."""

    def __init__(self, capacity: int = 8):
        self.capacity = capacity
        self.items: deque = deque(maxlen=capacity)

    def add(self, kind: str, content: dict, tick: int):
        self.items.append(dict(kind=kind, tick=tick, content=content))

    def recent(self, kind: str | None = None, n: int | None = None) -> list[dict]:
        items = [i for i in self.items if kind is None or i["kind"] == kind]
        return items[-n:] if n else items

    def last_about(self, patient_id: str) -> dict | None:
        for i in reversed(self.items):
            if i["content"].get("patient_id") == patient_id:
                return i
        return None

    def to_list(self) -> list[dict]:
        return list(self.items)

    def clear(self):
        self.items.clear()


class EpisodicMemory:
    """Persistent episodic memory (JSON file) with vector retrieval."""

    def __init__(self, path: str):
        self.path = path
        self.lock = threading.Lock()
        self.episodes: list[dict] = []
        self.load()

    def load(self):
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    self.episodes = json.load(f)
            except Exception:
                self.episodes = []

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.episodes, f, indent=2)

    def store(self, agent: str, summary: str, lesson: str, pattern: str, data: dict, session: str) -> dict:
        ep = dict(id="EP-" + uuid.uuid4().hex[:6].upper(), agent=agent, session=session,
                  time=time.strftime("%Y-%m-%d %H:%M:%S"), summary=summary, lesson=lesson,
                  pattern=pattern, data=data)
        with self.lock:
            self.episodes.append(ep)
            self.save()
        return ep

    def retrieve(self, query: str, agent: str | None = None, k: int = 2, min_sim: float = 0.22) -> list[dict]:
        with self.lock:
            eps = [e for e in self.episodes if agent is None or e["agent"] == agent]
        if not eps:
            return []
        idx = VectorIndex()
        for e in eps:
            idx.add(e["id"], e["summary"] + " " + e["lesson"], e)
        hits = idx.search(query, k=k, min_sim=min_sim)
        return [dict(similarity=h["score"], **h["payload"]) for h in hits]

    def reset(self):
        with self.lock:
            self.episodes = []
            self.save()

    def all(self) -> list[dict]:
        with self.lock:
            return list(self.episodes)
