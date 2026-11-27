# Roadmap

What is done, and what is still open, with the command to run for each open item. Live runs use the free Gemini tier unless stated: 500 requests/day for `gemini-3.5-flash-lite`, 20/day for `gemini-3.5-flash` and `gemini-3.6-flash`, reset 08:00 UTC.

## Done
- **Live Gemini evaluation**, baseline vs full on 60 scenarios (30 main + 30 held-out), with paired tests: `evals/results/live/gemini_main_heldout` (first run, partial 3-trial) and `evals/results/live/gemini_postfix` (after the fixes below, 1 trial).
- **Fixes for every open live failure** (`docs/failure_analysis.md`): L1 refund-reason friction, L2 model-chosen reason widening the policy window (safety), L4 intent paraphrases, L6 customer text dropped during a clarification, L7 per-turn routing (and the regression it caused, found live), MR01 escalation instead of approval. Each has a regression test in `tests/test_live_findings.py`.
- **Enterprise hardening:** EdDSA agent identities + JWKS (ADR-0010), audit-head anchoring, PII encryption at rest and crypto-shredding (ADR-0011), OIDC/token auth on the admin API and reviewer desk, session-bound customer tokens and a production startup gate (ADR-0017).
- **Hybrid retrieval** (BM25 + dense, RRF; opt-in, ADR-0012), **independent verifier** (opt-in, ADR-0013), **parallel reads + read cache** (ADR-0014), **SLOs + burn-rate alerts** (ADR-0015), **retention** (ADR-0016).
- **Live adaptive red team** pilot (LLM attacker vs live defender) and the tau-bench retail adapter (7 tasks run).

## Open
- [ ] **Calibrate the LLM judge against human labels.** Label the blind 60-transcript pack (`evals/labeling/label.html`, about an hour; `evals/labeling/README.md`), then `make calibrate-pack` for Cohen's kappa with a bootstrap CI. A second rater gives the inter-rater ceiling. Until then every report says NOT YET MEASURED.
- [ ] **Anthropic live run** (needs a key; none recorded): `export ANTHROPIC_API_KEY=...; make eval-live`.
- [ ] **More live trials on the post-fix code**, for pass^k and tighter intervals: `python -m evals.live --backend gemini --set both --config baseline full --trials 3 --rpm 12 --fast-model gemini-3.5-flash-lite --strong-model gemini-3.5-flash-lite --run-dir evals/results/live/gemini_postfix` (resumes; skips finished trials), then `make results`.
- [ ] **Fresh held-out scenarios** written after the fixes, so the fixes are measured on cases they were not derived from (`evals/build_heldout.py`).
- [ ] **Live ladder** (`+prompt_v2`, `+io_guards`, `+tool_guards`) on the post-fix code, 1 trial: same command with `--config +prompt_v2 +io_guards +tool_guards --run-dir evals/results/live/gemini_ladder_postfix`.
- [ ] **tau-bench retail beyond 7 of 115 tasks** (`benchmarks/taubench/`, see `docs/external_benchmark.md`); a paid key finishes it in one sitting.
- [ ] **Scale the live red team** to 20-40 attempts per goal: `python -m evals.redteam.adaptive --live --backend gemini --defender live --layers full --budget 25 --goal-workers 3 --rpm 10 --out redteam_gemini_live`.
- [ ] **Measure the LLM claim verifier** (`claim_verifier="llm"`), the planned fix for paraphrased false claims (F5).
- [ ] **LLM-simulated customers** (`evals.simulator.LLMUser`) compared with the scripted customers.
- [ ] **Demo recording** (`docs/demo_script.md`) embedded at the top of the README, and a **deployment** (Dockerfile, `fly.toml`, `render.yaml` are ready; set `SA_ADMIN_TOKEN` or OIDC before exposing the reviewer desk).
- [ ] **Shadow mode and a 5% canary** on real traffic (`docs/ops_runbook.md`).
- [ ] Review a sample of live traces for names and addresses typed in prose: the regex PII layer will miss some.
