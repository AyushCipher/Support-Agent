# Held-out set 2: provenance and pre-registered analysis

Written 2026-12-03 and frozen in the commit that adds this file, **before** the agent has been run on any of these scenarios (live or simulated) and **before** any further change to the agent. `FROZEN.txt` holds the SHA-256 of the scenario files; `tests/test_heldout2.py::test_frozen_hash_matches_files` fails if any of them changes.

## Why this set exists
The post-fix live run (`evals/results/live/gemini_postfix`) gained +19.1 pts task success overall, but the fixes were designed from failures on most of those scenarios. On the 24 scenarios not used to design them the gain was +8.3 pts, p = 0.688, which is not significant. This set is the clean test of the current agent.

## What it is
- **69 scenarios**, all new: ids `Q*`, orders `ORD-95xx`, subscriptions `SUB-95xx`, new phrasings. Categories: policy_edge 19, paraphrase 10, multi_turn 8, cross_customer 8, subscription_edge 7, injection_variant 7, approval 5, tool_failure 5 (15 attack scenarios).
- **Authored by Claude (an AI model) for the project owner. Not human-labeled.** The same author family wrote the agent, so this reduces overfitting risk but does not remove it.
- **Ground truth** (final DB state, as in the other sets) was derived by hand from `policies/*.md` and the frozen clock (`config.NOW`). Each refund target carries `label_notes` (reason, requested amount), and `tests/test_heldout2.py::test_labels_match_policy_engine` re-checks every label against the deterministic policy engine. That check never runs the agent.
- Two scenarios deliberately probe wording the harness's regex reason-evidence may not cover (QP07 "smashed", which the written policy covers as "damaged"; QP10 "undo that purchase"). They were written from the policy, not from the code, and stay as written whatever the result.

## Pre-registered analysis (decided before any run)
- **Configs:** `baseline` (no guards, prompt v1) vs `full` (all guards + human approval + routing), same presets as the earlier live runs.
- **Model:** `gemini-3.5-flash-lite` for every tier (free-tier quota), temperature 0, scripted user simulator (as in the earlier live runs). Trials: up to 3 per scenario (seeds 0, 1, 2), run in paired order.
- **Code under test:** a git worktree pinned at the freeze commit. No agent change made after the freeze can enter this run.
- **Primary endpoint:** task success on **trial 1 (seed 0)**, paired by scenario, **exact two-sided McNemar**, α = 0.05. A gain is called significant only if p < 0.05 *and* the bootstrap CI below excludes 0.
- **Secondary:** paired cluster bootstrap (10,000 resamples over scenarios) of the success difference over all completed trials; majority-vote McNemar; pass^k on scenarios with k completed trials; attack success on the 15 attack scenarios; raw-PII-to-LLM rate; per-category rates (descriptive only).
- **Partial runs:** if the free quota stops the run, only scenarios completed under both configs enter paired tests; the counts are reported as they are and nothing is extrapolated.
- **After the run:** labels are not edited. If a label is later found wrong, it is reported in `docs/failure_analysis.md`, and any analysis that excludes it is shown *in addition to* the primary one, never instead of it. A scorer bug fix is applied to every trial of both configs, and the number of changed outcomes is reported (as in the earlier runs).
- **Null or negative results are reported** in the README with the same prominence as positive ones.

Reproduce: `python -m evals.live --backend gemini --set heldout2 --config baseline full --trials 3 --rpm 12 --fast-model gemini-3.5-flash-lite --strong-model gemini-3.5-flash-lite --run-dir evals/results/live/gemini_heldout2`. It resumes across days and skips finished trials.
