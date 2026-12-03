# Interface and IDoc Failures Runbook

## Transient Errors
Errors CONN_TIMEOUT, LOCK_CONFLICT and PARTNER_UNAVAILABLE are transient: the partner endpoint or a database lock was briefly unavailable. Retry the job once. If the single retry succeeds the incident can be resolved; if the job has already been retried once, do not retry again and escalate to Integration Support.

## Data Errors
Errors MISSING_MASTER_DATA, MAPPING_ERROR and DUPLICATE_DOCUMENT are data errors. Retrying cannot fix them and can post duplicate documents. Do not retry. Escalate: missing vendor or customer master data goes to the Master Data team, mapping errors go to Integration Support, duplicates go to the Finance Operations team.

## Change Freeze
During a change freeze (month-end or release windows) no job may be retried or reprocessed by the service desk, even a transient one. Escalate to Integration Support and note that the freeze is active.

## What To Put In An Escalation
Name the job id, the interface type, the partner, the error code and the exact error text, what was already tried, and the business impact the user described.
