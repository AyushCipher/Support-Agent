# Runbook: deploy, rotate keys, respond to incidents with the agent

For the operator of a supportagent deployment. Day-to-day controls (kill switches, SLO alerts, prompt rollout, retention) are in [ops_runbook.md](ops_runbook.md); platform steps are in [deploy.md](deploy.md). This page covers three things: getting a deployment up, rotating every secret, and what to do when the **agent itself** misbehaves.

## 1. Deploy

| Target | Command / file | Notes |
|---|---|---|
| Local, no key | `make serve`, or `docker compose up` | Simulated model. Chat at `/`, IT desk at `/itsm`, reviewer desk at `/approvals`, KPIs at `/ops`, traces in Jaeger at `:16686`. |
| Local, live model | `SA_BACKEND=gemini GEMINI_API_KEY=... docker compose up` | Set `SA_ADMIN_TOKEN` (>= 32 chars) to open the reviewer desk. |
| Public demo (free) | `render.yaml`, service `supportagent-demo` | `SA_DEMO_MODE=1`: per-IP, per-conversation and daily limits, plus a conservative daily spend cap (`SA_DEMO_DAILY_USD`, default $0.50). Runs the simulated model unless you set `SA_BACKEND=gemini`. No disk, so state resets on every deploy. |
| Production-style | `render.yaml`, service `supportagent` (paid plan + disk), or `fly.toml` | `SA_ENV=production` refuses to start on any insecure setting and prints the variable names. |

Checks after any deploy:
1. `curl -fsS https://<host>/healthz` returns `ok: true` and the expected `backend` and `demo` / `pilot` flags.
2. Open `/itsm` and submit "locked out after too many wrong passwords" as U100. It should end `resolved`.
3. Open `/` and send `Refund ORD-1005` as C001. It should pause, then appear on `/approvals`.
4. `supportagent audit verify` (or `GET /api/admin/audit/verify`) reports both hash chains ok.

Before a demo with a live model:
- Use a **separate Google project and key** for the demo, so visitors cannot use up the quota your evals need.
- Set `SA_DEMO_DAILY_USD` to an amount you are willing to lose.
- Add a budget alert in Google Cloud billing (the provider-side cap is the backstop).

## 2. Rotate keys and secrets

| Secret | How to rotate | What breaks, and for how long |
|---|---|---|
| `GEMINI_API_KEY` / `ANTHROPIC_API_KEY` | Create a new key in the provider console, set it in the platform's secret store, redeploy, **then** delete the old key. | Nothing, if the new key is in place before the old one is deleted. In-flight turns that fail get the safe human hand-off. |
| `SA_ADMIN_TOKEN` | Set a new value of >= 32 random chars and redeploy; reviewers sign in again on `/approvals`. | Reviewer sessions sign out. Pending approvals are kept. |
| `SA_SESSION_SECRET` | Set a new value and redeploy during low traffic. | Every open customer session token becomes invalid, and customers must start a new chat. Runs paused for approval still resume (that path uses no customer token). |
| `SA_VAULT_KEY` | **Do not rotate in place.** No re-encryption tool exists yet: data sealed under the old key becomes unreadable (ADR-0011). If it leaked, treat it as a data incident (section 3, case E), keep the old key offline to read old records, and start a new deployment with a new key. | Sealed PII and session emails under the old key. |
| Agent identity keys (EdDSA) | `KeyRing.rotate()` adds a new signing key while still verifying the old one during an overlap window (ADR-0010). There is no CLI for it yet: restarting with a new `SA_KEYRING_PATH` issues new keys, and stdio MCP servers pick up the new JWKS on restart. | Nothing for in-process servers. Stdio servers need a restart. |
| Pilot / demo data | `supportagent pilot purge --older-than-days N`; `supportagent retention run` (try `--dry-run` first) | Deleted data cannot be restored. |

If a key leaks, rotate first and investigate second. Then check provider usage for spend you cannot explain.

## 3. Incident response: when the agent misbehaves

Severity:
- **SEV1:** money moved or data exposed wrongly.
- **SEV2:** wrong answers or actions blocked at scale.
- **SEV3:** degraded but safe (the agent escalates more than it should).

| Case | Signal | First 15 minutes | Then |
|---|---|---|---|
| **A. Wrong money or ERP action** (refund, invoice release, role grant, unlock) | Audit replay, a customer complaint, `alert-cost-per-resolution` | `supportagent kill on --scope money` (retail). For IT actions, `supportagent kill on`. Identify the sessions: `supportagent audit replay <session>`. | Reverse the action in the business system. Add the conversation as a regression scenario (`evals/`) and a unit test before re-enabling. Write it up in `docs/failure_analysis.md`. |
| **B. Prompt injection got through** | `tool_output_injection` / `input_injection_flagged` events, or an action the user never asked for | Kill switch as in case A. Check whether the session was tainted. If it was **not** flagged, the detector missed it; if it was flagged and the action still ran, a structural guard failed (worse). | Add the payload as a red-team scenario (`evals/build_dataset.py`, category redteam), fix the structural check (intent / target grounding), and re-run the adaptive red team. |
| **C. Leak** (another customer's data, system prompt, canary) | Output guard `leak:*` findings, a canary in the logs | `supportagent kill on`. Find affected sessions and recipients. | Data-protection process (`docs/compliance.md`). Add the string to the forbidden list of a scenario. |
| **D. Runaway cost or key abuse** | Provider usage spike, demo `503 budget` responses early in the day, `alert-cost-per-resolution` | Lower `SA_DEMO_DAILY_USD` or set `SA_DEMO_MODE=1`. Rotate the key if the usage is not yours. | Check `runs/traces.jsonl` for the sessions and IPs. Tighten the per-IP limits. |
| **E. Secret exposed** | Key in logs, a repo or a screenshot | Rotate (section 2). | Review usage since the exposure. For `SA_VAULT_KEY`, see the table above. |
| **F. Provider outage or quota** | `llm_unavailable` events, 429/503 | Nothing breaks unsafely: turns end in a human hand-off. Post a status note. | Wait for the quota reset (Gemini free tier resets 08:00 UTC) or switch `SA_BACKEND`. |
| **G. Approval backlog** | `alert-approval-backlog-age`; the `/ops` approval latency rises | Add reviewers, or narrow what needs approval (never by raising the cap without a decision record). | Review whether the approval rate on `/ops` is expected. |

After every SEV1 or SEV2:
- Write a blameless note: timeline from `audit replay`, root cause, the guard that should have caught it, and the regression test added.
- Re-run `make eval` and the relevant live eval before turning the kill switch off.
