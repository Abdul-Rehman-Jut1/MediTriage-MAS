"""
HTTP server (standard library only): serves the GUI and a small JSON API,
and streams live events to the browser with Server-Sent Events (SSE).
"""
from __future__ import annotations

import json
import mimetypes
import os
import queue
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from . import evaluation as EV
from . import knowledge as K
from .events import EventHub
from .llm import LLM
from .memory import EpisodicMemory
from .reasoning import REQUIRED_TECHNIQUES, TECHNIQUES, Context, run_technique
from .runtime import MASRuntime
from .tools import PROTOCOL_INDEX

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FRONTEND = os.path.join(ROOT, "frontend")
DATA = os.path.join(ROOT, "data")
CONFIG_PATH = os.path.join(ROOT, "config.json")


class App:
    def __init__(self):
        self.hub = EventHub(os.path.join(ROOT, "logs"))
        self.episodic = EpisodicMemory(os.path.join(DATA, "episodic_memory.json"))
        self.config = dict(provider="gemini", api_key="", model="", base_url="", temperature=0.7,
                           reasoning_effort="minimal", offline_fallback=True)
        # config.json = shared settings; config.local.json = private API key (git-ignored); env var wins
        for path in (CONFIG_PATH, os.path.join(ROOT, "config.local.json")):
            if os.path.exists(path):
                try:
                    self.config.update(json.load(open(path, encoding="utf-8")))
                except Exception:
                    pass
        if os.environ.get("GEMINI_API_KEY"):
            self.config["api_key"] = os.environ["GEMINI_API_KEY"]
        from .llm import BUDGET, LIMITER
        BUDGET["max"] = int(self.config.get("max_gemini_requests", 10) or 0)
        rpm = int(self.config.get("requests_per_minute", 15) or 0)
        LIMITER.interval = 60.0 / rpm if rpm else 0
        self.runtime: MASRuntime | None = None
        self.thread: threading.Thread | None = None
        self.eval = dict(status="idle", done=0, total=0, result=None, error="", last=None)
        self.eval_stop = False
        latest = os.path.join(ROOT, "results", "latest.json")
        if os.path.exists(latest):
            try:
                self.eval["result"] = json.load(open(latest, encoding="utf-8"))
            except Exception:
                pass

    def make_llm(self, seed=None, fallback=False, provider=None):
        c = self.config
        return LLM(provider or c["provider"], c.get("api_key", ""), c.get("model", ""), c.get("base_url", ""),
                   float(c.get("temperature", 0.7)), seed=seed, reasoning_effort=c.get("reasoning_effort", "minimal"),
                   fallback=fallback)

    def public_config(self):
        c = self.config
        k = c.get("api_key", "")
        return dict(provider=c["provider"], model=c.get("model"), temperature=c.get("temperature"),
                    reasoning_effort=c.get("reasoning_effort"), offline_fallback=c.get("offline_fallback", True),
                    has_key=bool(k), key_hint=(k[:4] + "..." + k[-4:]) if len(k) > 12 else "",
                    describe=self.make_llm().describe(), budget=LLM.budget())

    # ------------------------------------------------------------ demo
    def demo_start(self, body):
        if self.runtime and self.thread and self.thread.is_alive():
            self.runtime.pacer.stop()
            self.thread.join(timeout=5)
        self.hub.clear_history()
        self.runtime = MASRuntime(self.hub, self.make_llm(seed=int(body.get("seed", 7)),
                                                         fallback=bool(self.config.get("offline_fallback", True))),
                                  self.episodic,
                                  technique=body.get("technique", "cot"), speed=float(body.get("speed", 1.0)),
                                  fresh_memory=bool(body.get("fresh_memory", True)))
        self.hub.publish("demo_reset", state=self.runtime.snapshot(), episodes=self.episodic.all())
        self.thread = threading.Thread(target=self.runtime.run, daemon=True)
        self.thread.start()
        return dict(ok=True, session=self.runtime.session)

    def demo_control(self, body):
        rt = self.runtime
        if not rt:
            return dict(ok=False, error="demo not started")
        a = body.get("action")
        if a == "pause":
            rt.pacer.pause()
            rt._status("paused")
        elif a == "resume":
            rt.pacer.resume()
            rt._status("running")
        elif a == "step":
            rt.pacer.step()
            rt._status("stepping")
        elif a == "stop":
            rt.pacer.stop()
        elif a == "speed":
            rt.pacer.speed = float(body.get("speed", 1))
        return dict(ok=True)

    # ------------------------------------------------------------ eval
    def eval_start(self, body):
        if self.eval["status"] == "running":
            return dict(ok=False, error="evaluation already running")
        techs = [t for t in body.get("techniques", REQUIRED_TECHNIQUES) if t in TECHNIQUES]
        cases = body.get("cases") or [c["id"] for c in K.TEST_CASES]
        repeats = max(1, min(5, int(body.get("repeats", 3))))
        self.eval.update(status="running", done=0, total=len(techs) * len(cases) * repeats, error="", last=None)
        self.eval_stop = False

        def progress(done, total, rec):
            self.eval.update(done=done, total=total, last=rec)
            self.hub.publish("eval_progress", done=done, total=total, rec=rec)

        def work():
            try:
                # the evaluation needs hundreds of calls -> it runs on the offline simulated LLM
                res = EV.run_evaluation(lambda seed: self.make_llm(seed, provider="simulator"), techs, cases,
                                        repeats, progress, lambda: self.eval_stop)
                res["llm"] = self.make_llm(provider="simulator").describe()
                res["stamp"] = EV.save(res, os.path.join(ROOT, "results"))
                self.eval.update(status="done", result=res)
                self.hub.publish("eval_done", result=res)
            except InterruptedError:
                self.eval.update(status="stopped")
                self.hub.publish("eval_done", result=None, stopped=True)
            except Exception as e:
                traceback.print_exc()
                self.eval.update(status="error", error=str(e))
                self.hub.publish("eval_done", result=None, error=str(e))

        threading.Thread(target=work, daemon=True).start()
        return dict(ok=True, total=self.eval["total"])


APP: App | None = None


class Handler(BaseHTTPRequestHandler):
    server_version = "MediTriageMAS/1.0"

    def log_message(self, fmt, *args):  # keep the console quiet
        pass

    # ------------------------------------------------------------ utils
    def _json(self, obj, code=200):
        data = json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode() or "{}")
        except Exception:
            return {}

    def _file(self, path, download_name=None):
        if not os.path.isfile(path):
            self.send_error(404)
            return
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        if path.endswith(".js"):
            ctype = "application/javascript"
        with open(path, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype + ("; charset=utf-8" if ctype.startswith(("text", "application/j")) else ""))
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        if download_name:
            self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
        self.end_headers()
        self.wfile.write(data)

    # ------------------------------------------------------------ GET
    def do_GET(self):
        path = urlparse(self.path).path
        app = APP
        try:
            if path == "/api/stream":
                return self._stream()
            if path == "/api/config":
                return self._json(app.public_config())
            if path == "/api/meta":
                return self._json(dict(techniques=TECHNIQUES, required=REQUIRED_TECHNIQUES,
                                       cases=K.TEST_CASES, protocols=K.PROTOCOLS, examples=K.FEW_SHOT_EXAMPLES,
                                       esi_guide=K.ESI_GUIDE, scenario=_scenario_public()))
            if path == "/api/demo/state":
                rt = app.runtime
                return self._json(dict(state=rt.snapshot() if rt else None,
                                       history=list(app.hub.history)[-1500:] if rt else []))
            if path == "/api/memory":
                rt = app.runtime
                return self._json(dict(episodes=app.episodic.all(),
                                       stm=[dict(name=a.name, items=a.stm.to_list()) for a in rt.agents] if rt else []))
            if path == "/api/eval/status":
                e = dict(app.eval)
                return self._json(e)
            if path == "/api/logs/latest":
                logs = sorted(f for f in os.listdir(os.path.join(ROOT, "logs")) if f.endswith(".log"))
                if not logs:
                    return self._json(dict(error="no logs yet"), 404)
                return self._file(os.path.join(ROOT, "logs", logs[-1]), logs[-1])
            if path == "/api/results/latest.md":
                return self._file(os.path.join(ROOT, "results", "latest.md"), "comparison_results.md")
            if path.startswith("/api/results/csv/"):
                stamp = path.rsplit("/", 1)[-1]
                return self._file(os.path.join(ROOT, "results", f"comparison_{stamp}.csv"), f"comparison_{stamp}.csv")
            if path.startswith("/docs/"):
                return self._file(os.path.join(ROOT, "docs", os.path.basename(path)))
            # static GUI
            rel = "index.html" if path in ("/", "") else path.lstrip("/")
            full = os.path.normpath(os.path.join(FRONTEND, rel))
            if not full.startswith(FRONTEND):
                return self.send_error(403)
            return self._file(full)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            traceback.print_exc()
            self._json(dict(error=str(e)), 500)

    # ------------------------------------------------------------ POST
    def do_POST(self):
        path = urlparse(self.path).path
        app = APP
        body = self._body()
        try:
            if path == "/api/llm/test":
                try:
                    return self._json(app.make_llm().ping())
                except Exception as e:
                    return self._json(dict(ok=False, error=str(e)))
            if path == "/api/demo/start":
                return self._json(app.demo_start(body))
            if path == "/api/demo/control":
                return self._json(app.demo_control(body))
            if path == "/api/lab/run":
                case = next((c for c in K.TEST_CASES if c["id"] == body.get("case_id")), None)
                if case is None:
                    case = _custom_patient(body.get("patient", {}))
                t = body.get("technique", "cot")
                seed = body.get("seed")
                llm = app.make_llm(seed=int(seed) if seed not in (None, "") else None, fallback=True)
                res = run_technique(t, llm, case, Context())
                return self._json(dict(result=res.as_dict(case), patient=case,
                                       truth=K.ground_truth_esi(case)))
            if path == "/api/memory/reset":
                app.episodic.reset()
                app.hub.publish("episodic", episodes=[])
                return self._json(dict(ok=True))
            if path == "/api/memory/search":
                q = body.get("query", "")
                return self._json(dict(episodes=app.episodic.retrieve(q, k=5, min_sim=0.0),
                                       protocols=PROTOCOL_INDEX.search(q, k=3)))
            if path == "/api/eval/start":
                return self._json(app.eval_start(body))
            if path == "/api/eval/stop":
                app.eval_stop = True
                return self._json(dict(ok=True))
            return self._json(dict(error="unknown endpoint"), 404)
        except Exception as e:
            traceback.print_exc()
            return self._json(dict(error=str(e)), 500)

    # ------------------------------------------------------------ SSE
    def _stream(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        q = APP.hub.subscribe()
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while True:
                try:
                    ev = q.get(timeout=15)
                    self.wfile.write(f"data: {json.dumps(ev, default=str)}\n\n".encode())
                except queue.Empty:
                    self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            APP.hub.unsubscribe(q)


def _scenario_public():
    sc = K.demo_scenario()
    return dict(arrivals={str(t): dict(p, truth=K.ground_truth_esi(p)[0]) for t, p in sc["arrivals"].items()},
                vital_changes={str(t): v for t, v in sc["vital_changes"].items()}, existing=sc["existing"])


def _custom_patient(d):
    v = d.get("vitals", {})
    p = K.P(d.get("id", "CUSTOM"), d.get("name", "Custom patient"), int(d.get("age", 40)), d.get("sex", "M"),
            d.get("complaint", "unspecified"), [s.strip() for s in d.get("symptoms", []) if s.strip()],
            [h.strip() for h in d.get("history", []) if h.strip()],
            int(v.get("hr", 80)), int(v.get("sbp", 120)), int(v.get("rr", 16)), int(v.get("spo2", 98)),
            float(v.get("temp", 37)), int(v.get("gcs", 15)), int(v.get("pain", 0)),
            [w.strip() for w in d.get("workup", []) if w.strip()])
    p["ground_truth"], p["ground_truth_reason"] = K.ground_truth_esi(p)
    return p


def serve(host="127.0.0.1", port=8000):
    global APP
    APP = App()
    httpd = ThreadingHTTPServer((host, port), Handler)
    httpd.daemon_threads = True
    return httpd
