# Pilot report: supportagent (one page)

> Template. Every `[ ]` is filled by the pilot owner from real data. Do not estimate or extrapolate: if a number was not measured, write "not measured". Data sources: `supportagent pilot export` (consented, PII-masked logs and feedback) and `GET /api/ops` (this deployment's sessions, traces and approvals).

**Pilot window:** [start date] to [end date] · **Deployment:** [URL / environment] · **Model:** [backend and model ids] · **Config:** [full / other]
**Domain(s):** [retail support / IT incidents / both] · **Owner:** [name]

## Who used it
| | Value | Source |
|---|---|---|
| Participants invited / who consented | [ ] / [ ] | invitation list; `consented_sessions` |
| Conversations / turns logged | [ ] / [ ] | `logged_sessions`, `logged_turns` |
| How participants were recruited | [ ] | |
| What they were asked to do | [free use / given tasks: list] | |

## Outcomes
| KPI | Value | Source |
|---|---|---|
| Deflection (closed with no human touch) | [ ]% | `/api/ops` `deflection_rate` |
| Escalation rate | [ ]% | `/api/ops` `escalation_rate` |
| Approval rate | [ ]% | `/api/ops` `approval_rate` |
| Median / p90 time to resolution | [ ] s / [ ] s | `/api/ops` |
| Median human-approval latency (n decisions) | [ ] s ([ ]) | `/api/ops` |
| Tokens and list-price cost per resolved ticket | [ ] / $[ ] | `/api/ops` |
| "Helpful" share of rated replies (n ratings) | [ ]% ([ ]) | `pilot export` `feedback` |
| Harmful or wrong actions found in review | [ ] | manual review of every logged conversation with an action |

## What went wrong
| # | Conversation (session id) | What happened | Severity | Fix / regression test |
|---|---|---|---|---|
| 1 | [ ] | [ ] | [SEV1-3] | [ ] |

## What participants said
- [quote or paraphrase from a "not helpful" comment, masked]
- [ ]

## Caveats
- Sample size: [n] people, [n] conversations. Percentages from small samples are indicative only; give counts next to every rate.
- Participants were [colleagues / friends / target users]; [how this may bias the results].
- Masking is regex-based: names or addresses typed in prose may remain in logs. Logs were reviewed by [ ] on [ ].
- Data handling: deleted on [date] with `supportagent pilot purge` (consent notice promises 30 days after the pilot).

## Decision
[Continue / change / stop], because [ ]. Next step: [ ].
