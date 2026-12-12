"""
LLM LAYER
---------
The agents' brain is Google Gemini (gemini-3.5-flash-lite), called through Gemini's
OpenAI-compatible REST endpoint with the Python standard library (urllib), so
nothing needs installing. Settings live in config.json.

reasoning_effort = "minimal" switches off Gemini's hidden "thinking", so that the
prompting techniques (IO vs CoT vs ToT ...) are compared fairly: any reasoning the
model does must happen in the visible prompt/answer.

If the API cannot be reached during the LIVE DEMO (no internet, quota exhausted),
the call falls back to the offline simulated LLM (backend/simulator.py) so the
presentation never freezes; every fallback is counted and shown in the GUI.
The evaluation never falls back: a failed call is recorded as an error.
Every call is metered (tokens, latency) for the comparative evaluation.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

from .simulator import SimClinician

PROVIDERS = {
    "gemini": dict(label="Google Gemini", base_url="https://generativelanguage.googleapis.com/v1beta/openai",
                   model="gemini-3.1-flash-lite"),
    "simulator": dict(label="Offline simulated LLM", base_url="", model="sim-clinician-1"),
}


@dataclass
class LLMResponse:
    text: str
    tokens_in: int
    tokens_out: int
    latency: float           # seconds (virtual for the simulator)
    simulated: bool = False


@dataclass
class Meter:
    calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    latency: float = 0.0
    log: list = field(default_factory=list)

    def add(self, r: LLMResponse, label: str):
        self.calls += 1
        self.tokens_in += r.tokens_in
        self.tokens_out += r.tokens_out
        self.latency += r.latency
        self.log.append(dict(label=label, tokens=r.tokens_in + r.tokens_out, latency=round(r.latency, 3)))

    def as_dict(self):
        return dict(calls=self.calls, tokens_in=self.tokens_in, tokens_out=self.tokens_out,
                    tokens=self.tokens_in + self.tokens_out, latency=round(self.latency, 3))


def est_tokens(text: str) -> int:
    return max(1, len(text) // 4)


class QuotaExhausted(RuntimeError):
    """The API's DAILY request quota is used up - retrying is pointless until it resets."""


class RateLimiter:
    """Process-wide request pacing so all agents together stay under the API's
    requests-per-minute quota (Gemini free tier: 15/min) instead of hitting HTTP 429."""

    def __init__(self, per_minute: int = 15):
        self.lock = threading.Lock()
        self.interval = 60.0 / per_minute if per_minute else 0
        self.next_at = 0.0

    def wait(self):
        if not self.interval:
            return
        with self.lock:
            now = time.monotonic()
            start = max(now, self.next_at)
            self.next_at = start + self.interval
        if start > now:
            time.sleep(start - now)


LIMITER = RateLimiter(15)

# Hard cap on real Gemini requests per program run (config.json: max_gemini_requests).
# When it is used up, every agent automatically continues on the offline simulated LLM.
BUDGET = dict(max=10, used=0)


class LLM:
    def __init__(self, provider="gemini", api_key="", model="", base_url="", temperature=0.7, seed=None,
                 reasoning_effort="minimal", fallback=False):
        self.provider = provider if provider in PROVIDERS else "gemini"
        preset = PROVIDERS[self.provider]
        self.api_key = api_key
        self.model = preset["model"] if self.provider == "simulator" else (model or preset["model"])
        self.base_url = (base_url or preset["base_url"]).rstrip("/")
        self.temperature = temperature
        self.reasoning_effort = reasoning_effort
        self.fallback = fallback
        self.fallbacks = 0
        self.last_error = ""
        self.sim = SimClinician(seed)

    @property
    def is_simulated(self):
        return self.provider == "simulator"

    def describe(self):
        return f"{PROVIDERS[self.provider]['label']} - {self.model}"

    @staticmethod
    def budget():
        return dict(BUDGET)

    # -------------------------------------------------------------------------
    def complete(self, system: str, user: str, meta: dict | None = None, temperature: float | None = None,
                 meter: Meter | None = None, label: str = "") -> LLMResponse:
        meta = meta or {}
        temp = self.temperature if temperature is None else temperature
        if self.provider == "simulator":
            r = self._simulate(system, user, meta)
        elif BUDGET["max"] and BUDGET["used"] >= BUDGET["max"]:
            self.fallbacks += 1
            self.last_error = f"Gemini request limit reached ({BUDGET['max']} per run)"
            r = self._simulate(system, user, meta)
        else:
            BUDGET["used"] += 1
            try:
                r = self._openai(system, user, temp)
            except Exception as e:
                self.last_error = str(e)
                if not self.fallback:
                    raise
                self.fallbacks += 1
                r = self._simulate(system, user, meta)
        if meter is not None:
            meter.add(r, label or meta.get("task", "llm"))
        return r

    def _simulate(self, system, user, meta) -> LLMResponse:
        text = self.sim.respond(meta)
        ti, to = est_tokens(system + user), est_tokens(text)
        # virtual latency: ~0.35 s overhead + ~90 output tokens/s + prompt processing
        return LLMResponse(text, ti, to, 0.35 + to / 90 + ti / 4000, simulated=True)

    # ------------------------------------------------------------------ http
    def _post(self, url, payload, headers):
        data = json.dumps(payload).encode()
        last = None
        for attempt in range(5):
            LIMITER.wait()
            req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers})
            try:
                t0 = time.perf_counter()
                with urllib.request.urlopen(req, timeout=60) as resp:
                    out = json.loads(resp.read().decode())
                # latency of the successful request only (excludes quota waits and retries)
                return out, time.perf_counter() - t0
            except urllib.error.HTTPError as e:
                body = e.read().decode(errors="ignore")[:400]
                last = RuntimeError(f"HTTP {e.code}: {body}")
                if e.code == 429 and ("per day" in body.lower() or "perday" in body.lower() or "limit: 500" in body):
                    raise QuotaExhausted("Daily Gemini quota exhausted (free tier). It resets every 24 h.")
                if e.code in (429, 500, 502, 503, 504):   # rate limit / overload -> back off and retry
                    time.sleep(min(30, 3 * (attempt + 1) ** 2))
                    continue
                raise last
            except (urllib.error.URLError, TimeoutError) as e:
                last = RuntimeError(f"Connection failed: {getattr(e, 'reason', e)}")
                time.sleep(1.5)
        raise last

    def _openai(self, system, user, temp) -> LLMResponse:
        payload = dict(model=self.model, temperature=temp, max_tokens=1200,
                       messages=[dict(role="system", content=system), dict(role="user", content=user)])
        if self.reasoning_effort:
            payload["reasoning_effort"] = self.reasoning_effort
        out, latency = self._post(f"{self.base_url}/chat/completions", payload,
                                  {"Authorization": f"Bearer {self.api_key}"})
        if isinstance(out, list):
            out = out[0]
        if "error" in out:
            raise RuntimeError(str(out["error"])[:300])
        text = out["choices"][0]["message"].get("content") or ""
        u = out.get("usage") or {}
        return LLMResponse(text, u.get("prompt_tokens", est_tokens(system + user)),
                           u.get("completion_tokens", est_tokens(text)), latency)

    def ping(self) -> dict:
        t0 = time.perf_counter()
        r = self.complete("You are a health check.", "Reply with the single word: pong", dict(task="ping"),
                          temperature=0)
        if r.simulated and self.provider != "simulator":
            return dict(ok=False, error=f"Gemini request limit for this run is used up ({BUDGET['used']}/{BUDGET['max']}). "
                                        f"Restart the program (start.bat) to get 10 new requests.")
        return dict(ok=True, reply=r.text.strip()[:120], seconds=round(time.perf_counter() - t0, 2), simulated=False)
