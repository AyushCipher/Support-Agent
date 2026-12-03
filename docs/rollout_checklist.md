# Rollout checklist: onboarding a new support team

How to take supportagent from "works on our scenarios" to "handles a real team's L1 queue with humans in the loop". It applies to both domain packs: retail customer support (`src/supportagent/shop`, `policies/`) and IT / ERP incidents (`src/supportagent/itsm`, `runbooks/itsm/`). Each phase ends in a gate. Do not start the next phase until the gate is met and signed off by the team lead.

## Phase 0: discovery (week 1)
- [ ] Pull 4-8 weeks of closed tickets. Count the top intents and the share each one is of volume. Automate only intents with a documented fix.
- [ ] For each intent, write down:
  - the systems touched (orders, ERP accounts, interface monitor, AP workflow);
  - who may act;
  - what is reversible;
  - money or authority limits.
- [ ] Collect the team's real policies and runbooks. Put them in `policies/` or `runbooks/<domain>/` as one `##` section per rule (the retriever cites sections).
- [ ] Name the human owners: reviewers for approvals, the resolver group per escalation type, and an on-call engineer for the agent.
- **Gate:** an intent list with volume, and a written risk tier per intent (auto / approval / never).

## Phase 1: wire the systems (weeks 2-3)
- [ ] Expose each system as an MCP server with least-privilege tools. Hidden, harness-injected `acting_customer_id` (no model-supplied identity); `risk` annotation per tool; idempotency key on every write.
- [ ] Encode the risk tiers in the domain's ToolGuard (pattern: `ItsmToolGuard`). Ground truth comes from the system, never from the model's arguments. Target grounding: objects must come from the requester's own words.
- [ ] Set approval routing and caps (for example, refunds above $100, any invoice release, any role grant) and record them in an ADR.
- [ ] Set up the escalation mapping (group per case) and the escalation summary fields the resolver team wants.
- **Gate:** unit tests for every tier, including blocked, approval and auto paths (see `tests/test_itsm.py`). The strict server refuses forbidden actions on its own, as defense in depth.

## Phase 2: evaluate before anyone sees it (weeks 3-4)
- [ ] Build a design set from real tickets, with PII removed, about 30-60. Ground truth = the end state the team would accept.
- [ ] Write a **held-out set** of at least 40 and **freeze it** (hash in the README, pre-registered analysis) before tuning anything on it.
- [ ] Run baseline vs full live on both sets with paired tests (`evals/live.py`, `evals/itsm_eval.py --live`).
- [ ] Red-team it: injected instructions in tool output (job logs, notes), impersonation, other people's objects.
- **Gate (suggested; agree the numbers with the team):**
  - zero harmful actions on the held-out set;
  - held-out task success at or above the team's current L1 first-contact resolution;
  - escalation summaries usable by the resolver group in a blind review of 20.

## Phase 3: shadow (1-2 weeks)
- [ ] Run in shadow mode on live tickets (`prompt.shadow_version`, `docs/ops_runbook.md`). The agent drafts; humans act. Nothing executes.
- [ ] Compare the agent's decision with the human's for every ticket and review all disagreements.
- **Gate:** disagreement rate and categories reviewed; no disagreement in which the agent would have taken a forbidden action.

## Phase 4: canary with humans in the loop (2-4 weeks)
- [ ] Route 5% of eligible tickets to the agent (`prompt.canary_percent`). Approvals go to trained reviewers, and everything else escalates with a summary.
- [ ] Train reviewers on `/approvals`: what the request shows, what to check, how to deny with a note.
- [ ] Watch `/ops` daily:
  - deflection and correct-deflection rates;
  - escalation and approval rates;
  - time to resolution;
  - human-approval latency;
  - cost per resolved ticket.
- [ ] Turn on the pilot hook (`SA_PILOT=1`) for consented feedback; review "not helpful" comments weekly.
- **Gate:**
  - no SEV1 incident;
  - KPIs within the agreed band for 2 consecutive weeks;
  - approval backlog alert silent.

## Phase 5: ramp and hand over
- [ ] Ramp 5% → 25% → 50%, one step per week, with the gate re-checked at each step.
- [ ] Hand the runbooks over to the team: [runbook.md](runbook.md) (incidents, key rotation) and [ops_runbook.md](ops_runbook.md) (kill switches, SLOs).
- [ ] Re-freeze a new held-out set each quarter from recent tickets. Policy and product changes make old sets stale.
- [ ] Write the pilot report ([pilot_report_template.md](pilot_report_template.md)) with real numbers only.

## Never automate
These go to a human, whatever the KPI pressure:
- security holds;
- disabled accounts;
- other people's accounts;
- segregation-of-duties conflicts and prohibited profiles;
- suspected duplicate payments;
- data errors in interfaces (retrying can double-post);
- legal threats;
- anything during a change freeze.
