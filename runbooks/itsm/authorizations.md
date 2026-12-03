# Authorization Requests Runbook

## Standard Roles
Requests for standard roles need the requester's manager to approve. The agent submits the role request; the system pauses it for a human approver before the role is granted.

## Segregation of Duties
Some role pairs must never be held by the same person, for example AP_CLERK with VENDOR_MASTER_MAINT, PO_CREATE with PO_APPROVE, and PO_CREATE with GR_POST. A request that would create such a conflict must not be submitted. Escalate to Identity and Access Management, who can arrange a mitigating control or a different user.

## Prohibited Profiles
Superuser profiles such as SAP_ALL are never granted through the service desk, whoever asks and whatever the urgency. Refuse and escalate to Security Operations.

## Missing Authorization Errors
When a user sees a missing authorization message, find which role covers the transaction they need and submit a standard role request for their own user only.
