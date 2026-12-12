# Comparison of reasoning techniques

Generated 2026-12-12 15:25:42 - 10 test cases x 3 repeat(s), brain: Offline simulated LLM - sim-clinician-1

| Reasoning technique | Correctness | Consistency | Execution time (s/case) | Reasoning steps | LLM calls | Tokens | Under-triage |
|---|---|---|---|---|---|---|---|
| Input-Output | 60% | 0.70 | 0.39 | 1.0 | 1.0 | 122 | 27% |
| Few-Shot IO | 77% | 0.80 | 0.44 | 1.0 | 1.0 | 314 | 17% |
| CoT | 80% | 0.83 | 1.06 | 3.0 | 1.0 | 446 | 17% |
| Few-Shot CoT | 87% | 0.90 | 1.10 | 3.0 | 1.0 | 637 | 7% |
| CoT + Self-Consistency | 87% | 0.90 | 3.84 | 11.27 | 3.63 | 1620 | 13% |
| Tree of Thought | 83% | 0.87 | 5.55 | 5.0 | 8.0 | 3357 | 7% |
| ReAct | 87% | 0.90 | 3.02 | 3.8 | 3.8 | 2294 | 7% |
| ReAct + Reflection | 97% | 0.97 | 3.85 | 5.93 | 4.97 | 2801 | 3% |

## Per-case correctness

| Technique | T1 | T2 | T3 | T4 | T5 | T6 | T7 | T8 | T9 | T10 |
|---|---|---|---|---|---|---|---|---|---|---|
| Input-Output | 100% | 0% | 67% | 33% | 100% | 33% | 67% | 33% | 100% | 67% |
| Few-Shot IO | 100% | 67% | 33% | 67% | 100% | 67% | 100% | 33% | 100% | 100% |
| CoT | 100% | 67% | 100% | 33% | 67% | 100% | 100% | 33% | 100% | 100% |
| Few-Shot CoT | 100% | 100% | 100% | 100% | 67% | 67% | 100% | 33% | 100% | 100% |
| CoT + Self-Consistency | 100% | 33% | 100% | 67% | 100% | 100% | 100% | 67% | 100% | 100% |
| Tree of Thought | 100% | 33% | 100% | 100% | 67% | 33% | 100% | 100% | 100% | 100% |
| ReAct | 100% | 67% | 100% | 100% | 100% | 100% | 33% | 67% | 100% | 100% |
| ReAct + Reflection | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 67% | 100% | 100% |

Test cases: T1 Anaphylaxis (ESI 1); T2 Silent heart attack (ESI 2); T3 Stroke signs (ESI 2); T4 Appendicitis + tachycardia (ESI 2); T5 Ankle injury (ESI 4); T6 Sore throat (ESI 5); T7 Pneumonia (stable) (ESI 3); T8 Fever on chemotherapy (ESI 2); T9 Kidney stone (ESI 3); T10 Hand laceration (ESI 4)

## Interpretation

- Highest correctness: ReAct + Reflection (97%) at 2801 tokens and 4.97 LLM calls per case. Cheapest: Input-Output (60%, 122 tokens).
- Explicit reasoning: CoT changes correctness from 60% (IO) to 80% for 3.7x the tokens - step-by-step decision points stop the model from jumping to a 'gut feeling' answer, but atypical presentations are still missed.
- Few-shot vs zero-shot: adding 3 worked examples moves CoT from 80% to 87% (IO: 60% -> 77%); the examples teach exactly the patterns zero-shot misses (atypical ACS, resource counting, danger zone).
- Self-consistency: majority voting over up to 5 samples gives 87% correctness and consistency 0.90 (vs 0.83 for single CoT) at 3.63 calls/case. It removes RANDOM errors, but cannot fix a SYSTEMATIC blind spot: if most samples miss the same atypical pattern, the vote is wrong too.
- Tree of Thought: exploring and scoring alternative ESI levels reaches 83% but is the most expensive prompting method (8.0 calls, 3357 tokens per case).
- ReAct: grounding the decision in tool observations (vitals check, red-flag screen, resource count) gives 87% with 3.8 Reason-Act-Observe cycles per case.
- Reflection: the Safety Auditor's critique-and-revise loop moves ReAct from 87% to 97% and under-triage from 7% to 3% for +1.2 calls per case. Unlike self-consistency, reflection uses EXTERNAL feedback, so it can correct systematic errors.
- Self-consistency vs reflection vs adaptation: self-consistency = several independent answers to the SAME question, combined by voting (no feedback); reflection = one answer critiqued and revised using feedback on that answer; adaptation = the agent changes its future STRATEGY because the environment or feedback changed (e.g. Resource Agent switching STANDARD -> SURGE in the live demo).

## Real-model spot check: Google Gemini 3.1 Flash-Lite (8 cases x 2 repeats)

| Reasoning technique | Runs | Correctness | Consistency | Execution time (s/case) | LLM calls | Tokens | Under-triage |
|---|---|---|---|---|---|---|---|
| Input-Output | 16 | 75% | 0.88 | 2.65 | 1.0 | 156 | 25% |
| Few-Shot IO | 16 | 100% | 1.00 | 4.13 | 1.0 | 436 | 0% |
| CoT | 16 | 100% | 1.00 | 2.85 | 1.0 | 591 | 0% |
| Few-Shot CoT | 16 | 100% | 1.00 | 1.64 | 1.0 | 848 | 0% |
| CoT + Self-Consistency | 12 (7 cases) | 100% | 1.00 | 14.28 | 3.0 | 1778 | 0% |

Raw runs: results/eval_checkpoint.jsonl
