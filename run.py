"""
MediTriage-MAS launcher.

    python run.py                 -> starts the GUI at http://localhost:8000 and opens the browser
    python run.py --port 8080     -> another port
    python run.py --demo          -> runs the live demo in the terminal (writes logs/demo_*.log)
    python run.py --evaluate      -> runs the comparative evaluation in the terminal (writes results/)

No packages to install: only the Python 3.10+ standard library is used.
"""
import argparse
import os
import sys
import threading
import webbrowser

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main():
    ap = argparse.ArgumentParser(description="MediTriage Multi-Agent System")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--demo", action="store_true", help="run the demo in the terminal")
    ap.add_argument("--evaluate", action="store_true", help="run the comparative evaluation in the terminal")
    ap.add_argument("--technique", default="cot")
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--cases", default="T1,T2,T3,T4,T5,T6,T7,T8,T9,T10", help="comma separated test case ids")
    args = ap.parse_args()

    from backend import server

    if args.demo or args.evaluate:
        app = server.App()
        if args.demo:
            from backend.runtime import MASRuntime
            for run, fresh in ((1, True), (2, False)):
                print(f"\n========== DEMO SHIFT {run} ({'empty' if fresh else 'remembered'} episodic memory) ==========")
                rt = MASRuntime(app.hub, app.make_llm(seed=7, fallback=True), app.episodic, technique=args.technique, speed=1000,
                                fresh_memory=fresh)
                path = rt.run()
                print(open(path, encoding="utf-8").read())
                print("Log written to", path)
        if args.evaluate:
            from backend import evaluation as EV
            from backend.reasoning import TECHNIQUES
            from backend import knowledge as K
            techs =["io", "fewshot_io", "cot", "fewshot_cot", "self_consistency", "tot", "react", "react_reflection"]

            def prog(d, t, r):
                print(f"\r  {d}/{t}  {TECHNIQUES[r['technique']]:<24} {r['case']:<4} ESI {r['esi']} "
                      f"(truth {r['truth']}) {'OK ' if r['correct'] else 'X  '}", end="", flush=True)
            from backend.llm import QuotaExhausted
            model = app.make_llm(provider="simulator").describe()
            try:
                res = EV.run_evaluation(lambda s: app.make_llm(s, provider="simulator"), techs,
                                        args.cases.split(","), args.repeats, prog)
            except QuotaExhausted as e:
                print(f"\n\n{e}\nFinished runs are saved in results/eval_checkpoint.jsonl - run the same command "
                      f"again after the quota resets and it continues where it stopped.")
                return
            res["llm"] = model
            EV.save(res, os.path.join(server.ROOT, "results"))
            print("\n\n" + EV.to_markdown(res))
        return

    httpd = server.serve(args.host, args.port)
    url = f"http://localhost:{args.port}"
    print("=" * 60)
    print("  MediTriage-MAS  |  Multi-Agent Emergency Triage System")
    print(f"  GUI running at:  {url}")
    print(f"  Brain:           {server.APP.make_llm().describe()} (max {server.APP.config.get('max_gemini_requests', 10)} requests per run)")
    print("  Press Ctrl+C to stop")
    print("=" * 60)
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
