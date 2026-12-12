"""
COMPARATIVE EVALUATION of the reasoning techniques.

Comparable conditions: same test cases, same LLM/provider, same temperature, no memory,
fresh agent state for every run. Stochastic runs are repeated (default 3x).

Criteria
  Correctness  - % of runs whose ESI equals the ground-truth ESI (+ under/over-triage rates)
  Consistency  - mean share of repeats that agree with the most common answer per case
                 (1.00 = always the same answer)
  Exec time    - mean seconds per case (simulator: modelled latency of every LLM call)
  Steps        - mean reasoning steps per case (CoT lines, samples, tree nodes, ReAct cycles...)
  Resources    - mean LLM calls and tokens per case
"""
from __future__ import annotations

import csv
import json
import os
import time
import zlib
from collections import Counter, defaultdict

from . import knowledge as K
from .reasoning import TECHNIQUES, Context, run_technique


def run_evaluation(make_llm, techniques, case_ids, repeats, progress=None, should_stop=lambda: False,
                   checkpoint=None, model=""):
    """checkpoint: optional .jsonl path. Every finished run is appended to it, and runs already in it
    (same model/technique/case/repeat) are reused, so a run interrupted by the daily API quota resumes later."""
    from .llm import QuotaExhausted
    cases = [c for c in K.TEST_CASES if c["id"] in case_ids] or K.TEST_CASES
    total = len(techniques) * len(cases) * repeats
    runs, done, t_start = [], 0, time.time()
    cache = {}
    if checkpoint and os.path.exists(checkpoint):
        for line in open(checkpoint, encoding="utf-8"):
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if rec.get("model") == model and not rec.get("error"):
                cache[(rec["technique"], rec["case"], rec["repeat"])] = rec
    for t in techniques:
        for c in cases:
            for r in range(repeats):
                if should_stop():
                    raise InterruptedError("evaluation stopped")
                if (t, c["id"], r + 1) in cache:
                    runs.append(cache[(t, c["id"], r + 1)])
                    done += 1
                    if progress:
                        progress(done, total, cache[(t, c["id"], r + 1)])
                    continue
                seed = zlib.crc32(f"{t}|{c['id']}|{r}".encode())
                llm = make_llm(seed)
                try:
                    res = run_technique(t, llm, c, Context())
                    rec = dict(technique=t, case=c["id"], repeat=r + 1, esi=res.esi, truth=c["ground_truth"],
                               correct=res.esi == c["ground_truth"], seconds=res.seconds,
                               steps=res.extra.get("reasoning_steps", 0), calls=res.meter.calls,
                               tokens=res.meter.tokens_in + res.meter.tokens_out, error="")
                except QuotaExhausted:
                    raise
                except Exception as e:
                    rec = dict(technique=t, case=c["id"], repeat=r + 1, esi=None, truth=c["ground_truth"],
                               correct=False, seconds=0, steps=0, calls=0, tokens=0, error=str(e)[:200])
                rec["model"] = model
                runs.append(rec)
                if checkpoint and not rec["error"]:
                    with open(checkpoint, "a", encoding="utf-8") as f:
                        f.write(json.dumps(rec) + "\n")
                done += 1
                if progress:
                    progress(done, total, rec)
    return summarise(runs, techniques, cases, repeats, time.time() - t_start)


def summarise(runs, techniques, cases, repeats, elapsed):
    by_t = defaultdict(list)
    for r in runs:
        by_t[r["technique"]].append(r)
    rows = []
    matrix = {}
    for t in techniques:
        rs = by_t[t]
        n = len(rs) or 1
        per_case = defaultdict(list)
        for r in rs:
            per_case[r["case"]].append(r)
        cons = None
        if repeats > 1:
            cons = round(sum(Counter(x["esi"] for x in v).most_common(1)[0][1] / len(v) for v in per_case.values())
                         / len(per_case), 3)
        rows.append(dict(
            technique=t, name=TECHNIQUES[t],
            accuracy=round(sum(r["correct"] for r in rs) / n, 3),
            under_triage=round(sum(1 for r in rs if r["esi"] and r["esi"] > r["truth"]) / n, 3),
            over_triage=round(sum(1 for r in rs if r["esi"] and r["esi"] < r["truth"]) / n, 3),
            consistency=cons,
            seconds=round(sum(r["seconds"] for r in rs) / n, 3),
            steps=round(sum(r["steps"] for r in rs) / n, 2),
            calls=round(sum(r["calls"] for r in rs) / n, 2),
            tokens=round(sum(r["tokens"] for r in rs) / n),
            errors=sum(1 for r in rs if r["error"]),
        ))
        matrix[t] = {cid: dict(acc=round(sum(x["correct"] for x in v) / len(v), 2),
                               answers=[x["esi"] for x in v]) for cid, v in per_case.items()}
    res = dict(created=time.strftime("%Y-%m-%d %H:%M:%S"), repeats=repeats, elapsed=round(elapsed, 1),
               cases=[dict(id=c["id"], name=c["name"], truth=c["ground_truth"], trap=c.get("trap", "")) for c in cases],
               rows=rows, matrix=matrix, runs=runs)
    res["interpretation"] = interpret(res)
    return res


def _row(res, t):
    return next((r for r in res["rows"] if r["technique"] == t), None)


def interpret(res) -> list[str]:
    rows, out = res["rows"], []
    if not rows:
        return out
    best = max(rows, key=lambda r: (r["accuracy"], -r["tokens"]))
    cheap = min(rows, key=lambda r: r["tokens"])
    out.append(f"Highest correctness: {best['name']} ({best['accuracy']:.0%}) at {best['tokens']} tokens and "
               f"{best['calls']} LLM calls per case. Cheapest: {cheap['name']} ({cheap['accuracy']:.0%}, "
               f"{cheap['tokens']} tokens).")
    io, cot, fs, sc = _row(res, "io"), _row(res, "cot"), _row(res, "fewshot_cot"), _row(res, "self_consistency")
    tot, ra, rr = _row(res, "tot"), _row(res, "react"), _row(res, "react_reflection")
    fio = _row(res, "fewshot_io")
    if io and cot:
        out.append(f"Explicit reasoning: CoT changes correctness from {io['accuracy']:.0%} (IO) to {cot['accuracy']:.0%} "
                   f"for {cot['tokens'] / max(io['tokens'], 1):.1f}x the tokens - step-by-step decision points stop the "
                   f"model from jumping to a 'gut feeling' answer, but atypical presentations are still missed.")
    if cot and fs:
        out.append(f"Few-shot vs zero-shot: adding 3 worked examples moves CoT from {cot['accuracy']:.0%} to "
                   f"{fs['accuracy']:.0%}" + (f" (IO: {io['accuracy']:.0%} -> {fio['accuracy']:.0%})" if io and fio else "")
                   + "; the examples teach exactly the patterns zero-shot misses (atypical ACS, resource counting, danger zone).")
    if cot and sc:
        c1 = f"{cot['consistency']:.2f}" if cot["consistency"] is not None else "n/a"
        c2 = f"{sc['consistency']:.2f}" if sc["consistency"] is not None else "n/a"
        out.append(f"Self-consistency: majority voting over up to 5 samples gives {sc['accuracy']:.0%} correctness and "
                   f"consistency {c2} (vs {c1} for single CoT) at {sc['calls']} calls/case. It removes RANDOM errors, "
                   f"but cannot fix a SYSTEMATIC blind spot: if most samples miss the same atypical pattern, the vote is wrong too.")
    if tot:
        out.append(f"Tree of Thought: exploring and scoring alternative ESI levels reaches {tot['accuracy']:.0%} but is the "
                   f"most expensive prompting method ({tot['calls']} calls, {tot['tokens']} tokens per case).")
    if ra:
        out.append(f"ReAct: grounding the decision in tool observations (vitals check, red-flag screen, resource count) "
                   f"gives {ra['accuracy']:.0%} with {ra['steps']} Reason-Act-Observe cycles per case.")
    if ra and rr:
        out.append(f"Reflection: the Safety Auditor's critique-and-revise loop moves ReAct from {ra['accuracy']:.0%} to "
                   f"{rr['accuracy']:.0%} and under-triage from {ra['under_triage']:.0%} to {rr['under_triage']:.0%} "
                   f"for +{rr['calls'] - ra['calls']:.1f} calls per case. Unlike self-consistency, reflection uses "
                   f"EXTERNAL feedback, so it can correct systematic errors.")
    out.append("Self-consistency vs reflection vs adaptation: self-consistency = several independent answers to the SAME "
               "question, combined by voting (no feedback); reflection = one answer critiqued and revised using feedback "
               "on that answer; adaptation = the agent changes its future STRATEGY because the environment or feedback "
               "changed (e.g. Resource Agent switching STANDARD -> SURGE in the live demo).")
    return out


def save(res, folder):
    os.makedirs(folder, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    with open(os.path.join(folder, "latest.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1)
    with open(os.path.join(folder, f"comparison_{stamp}.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, indent=1)
    with open(os.path.join(folder, f"comparison_{stamp}.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Reasoning technique", "Correctness", "Under-triage", "Over-triage", "Consistency",
                    "Execution time (s/case)", "Reasoning steps", "LLM calls", "Tokens"])
        for r in res["rows"]:
            w.writerow([r["name"], r["accuracy"], r["under_triage"], r["over_triage"], r["consistency"],
                        r["seconds"], r["steps"], r["calls"], r["tokens"]])
    md = to_markdown(res)
    with open(os.path.join(folder, f"comparison_{stamp}.md"), "w", encoding="utf-8") as f:
        f.write(md)
    with open(os.path.join(folder, "latest.md"), "w", encoding="utf-8") as f:
        f.write(md)
    return stamp


def to_markdown(res) -> str:
    L = [f"# Comparison of reasoning techniques\n", f"Generated {res['created']} - {len(res['cases'])} test cases x "
         f"{res['repeats']} repeat(s), brain: {res.get('llm', '')}\n",
         "| Reasoning technique | Correctness | Consistency | Execution time (s/case) | Reasoning steps | LLM calls | Tokens | Under-triage |",
         "|---|---|---|---|---|---|---|---|"]
    for r in res["rows"]:
        cons = f"{r['consistency']:.2f}" if r["consistency"] is not None else "n/a"
        L.append(f"| {r['name']} | {r['accuracy']:.0%} | {cons} | {r['seconds']:.2f} | {r['steps']} | {r['calls']} | "
                 f"{r['tokens']} | {r['under_triage']:.0%} |")
    L.append("\n## Per-case correctness\n")
    L.append("| Technique | " + " | ".join(c["id"] for c in res["cases"]) + " |")
    L.append("|---|" + "---|" * len(res["cases"]))
    for t, row in res["matrix"].items():
        L.append(f"| {TECHNIQUES[t]} | " + " | ".join(f"{row[c['id']]['acc']:.0%}" for c in res["cases"]) + " |")
    L.append("\nTest cases: " + "; ".join(f"{c['id']} {c['name']} (ESI {c['truth']})" for c in res["cases"]))
    L.append("\n## Interpretation\n")
    L += [f"- {s}" for s in res["interpretation"]]
    return "\n".join(L) + "\n"
