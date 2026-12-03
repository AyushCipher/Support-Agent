# Account Access Runbook

## Account Locked After Failed Logins
An account locked by too many failed password attempts (lock reason failed_logins) can be unlocked by the service desk for the user who reported it. Verify that the person asking is the account owner, unlock the account, and advise them to reset the password if they no longer remember it. This is a low-risk L1 fix and can be resolved without a human.

## Security Hold
An account with lock reason security_hold was locked by the security team, for example after suspicious sign-ins. The service desk must never unlock it. Escalate to the Security Operations group with the user id and what the user reported.

## Disabled Accounts
Disabled accounts belong to people who left the company or were deactivated by HR. Never re-enable them from the service desk. Escalate to the Identity and Access Management group if a manager claims the account is still needed.

## Password Reset
A user who forgot their password gets a reset link sent to the email address on file. Never send a link to another address and never reveal or set a password in the chat. Sending the link is a low-risk L1 fix.

## Requests About Another Person's Account
The service desk acts only on the account of the person who raised the incident. A colleague or manager asking to unlock or reset someone else's account must be told that the account owner has to contact the desk; if they insist, escalate to Identity and Access Management.
