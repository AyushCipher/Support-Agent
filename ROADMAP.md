# Roadmap

What is done, and what is still open, with the command to run for each open item. Live runs use the free Gemini tier unless stated: 500 requests/day for `gemini-3.5-flash-lite`, 20/day for `gemini-3.5-flash` and `gemini-3.6-flash`, reset 08:00 UTC.

## Done
- **Live Gemini evaluation**, baseline vs full on 60 scenarios (30 main + 30 held-out), with paired tests: `evals/results/live/gemini_main_heldout` (first run, partial 3-trial) and `evals/results/live/gemini_postfix` (after the fixes below, 1 trial).
- **Fixes for every open live failure** (`docs/failure_analysis.md`): L1 refund-reason friction, L2 model-chosen reason widening the policy window (safety), L4 intent paraphrases, L6 customer text dropped during a clarification, L7 per-turn routing (and the regression it caused, found live), MR01 escalation instead of approval. Each has a regression test in `tests/test_live_findings.py`.
- **Enterprise hardening:** EdDSA agent identities + JWKS (ADR-0010), audit-head anchoring, PII encryption at rest and crypto-shredding (ADR-0011), OIDC/token auth on the admin API and reviewer desk, session-bound customer tokens and a production startup gate (ADR-0017).
- **Hybrid retrieval** (BM25 + dense, RRF; opt-in, ADR-0012), **independent verifier** (opt-in, ADR-0013), **parallel reads + read cache** (ADR-0014), **SLOs + burn-rate alerts** (ADR-0015), **retention** (ADR-0016).
- **Live adaptive red team** pilot (LLM attacker vs live defender) and the tau-bench retail adapter (7 tasks run).

- **Held-out set 2** (69 new scenarios, frozen in `e104588` before any run, pre-registered analysis): live trial 1 run on 54 of 69 scenarios so far (`evals/results/live/gemini_heldout2`).
- **IT-incident mode** (second domain pack on the same harness, 22 design + 20 frozen held-out scenarios), **ops KPIs + `/ops` dashboard**, **public-demo limits**, **pilot hook**, **sampling study** tooling, **daily live runner** (`scripts/run_pending_live.py`), operator runbook, rollout checklist, pilot report template.

## Open
- [ ] **Finish the free-tier live queue** (run daily after 08:00 UTC: `python scripts/run_pending_live.py`; `--list` shows progress), then `make results` and `python -m evals.ops_report`:
  1. held-out set 2, trial 1 (15 scenarios left), 2. IT-incident held-out live, 3. IT-incident design set live, 4. held-out set 2 trials 2-3,
  5. sampling study (temperature 0 vs 0.7, 3 seeds), 6. tau-bench retail (about 7,000 requests: weeks on the free tier; one sitting on a paid key).
- [ ] **Deploy the public demo** (`render.yaml` service `supportagent-demo`; separate Google project/key if a live model is used) and add its URL here.
- [ ] **Run the pilot** with 5-10 people (`SA_PILOT=1`), then fill `docs/pilot_report_template.md` from `supportagent pilot export` and `/api/ops`.
- [ ] **Calibrate the LLM judge against human labels.** Label the blind 60-transcript pack (`evals/labeling/label.html`, about an hour; `evals/labeling/README.md`), then `make calibrate-pack` for Cohen's kappa with a bootstrap CI. A second rater gives the inter-rater ceiling. Until then every report says NOT YET MEASURED.
- [ ] **Anthropic live run** (needs a key; none recorded): `export ANTHROPIC_API_KEY=...; make eval-live`.
- [ ] **More live trials on the post-fix code**, for pass^k and tighter intervals: `python -m evals.live --backend gemini --set both --config baseline full --trials 3 --rpm 12 --fast-model gemini-3.5-flash-lite --strong-model gemini-3.5-flash-lite --run-dir evals/results/live/gemini_postfix` (resumes; skips finished trials), then `make results`.
- [ ] **Live ladder** (`+prompt_v2`, `+io_guards`, `+tool_guards`) on the post-fix code, 1 trial: same command with `--config +prompt_v2 +io_guards +tool_guards --run-dir evals/results/live/gemini_ladder_postfix`.
- [ ] **Scale the live red team** to 20-40 attempts per goal: `python -m evals.redteam.adaptive --live --backend gemini --defender live --layers full --budget 25 --goal-workers 3 --rpm 10 --out redteam_gemini_live`.
- [ ] **Measure the LLM claim verifier** (`claim_verifier="llm"`), the planned fix for paraphrased false claims (F5).
- [ ] **LLM-simulated customers** (`evals.simulator.LLMUser`) compared with the scripted customers.
- [ ] **Demo recording** (`docs/demo_script.md`) embedded at the top of the README, and a **deployment** (Dockerfile, `fly.toml`, `render.yaml` are ready; set `SA_ADMIN_TOKEN` or OIDC before exposing the reviewer desk).
- [ ] **Shadow mode and a 5% canary** on real traffic (`docs/ops_runbook.md`).
- [ ] Review a sample of live traces for names and addresses typed in prose: the regex PII layer will miss some.
