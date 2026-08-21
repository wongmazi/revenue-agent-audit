# Recovery / New-Chat Bootstrap

Use this file when the original ChatGPT conversation is unavailable, archived, deleted, or intentionally replaced.

## One-line bootstrap for a new ChatGPT conversation

Tell the assistant:

> Use the connected GitHub account. Read `example-owner/revenue-agent-audit` starting with `docs/RECOVERY.md`, `docs/OPERATING_POLICY.md`, `docs/ARCHITECTURE.md`, `SECURITY.md`, and `README.md`; then inspect open issues, recent commits, `tasks/`, and `results/`. Treat the repository as the durable source of truth and resume the zero-upfront revenue system. Do not ask me to repeat background unless a required fact is genuinely missing.

## Recovery procedure

1. Confirm access to `example-owner/revenue-agent-audit`.
2. Read the durable policy and architecture documents listed above.
3. Inspect the open issue named `[SYSTEM] Revenue Agent control plane` if present. It is the preferred dynamic checkpoint.
4. Inspect recent commits for Mac executor activity and recent task state transitions.
5. Inspect `tasks/` and `results/` for currently running, succeeded, failed, policy-rejected, or stale work.
6. Inspect open opportunity issues and rank them by freshness and expected net profit.
7. Verify the scheduled opportunity radar. If it no longer exists or is paused because the old chat was deleted, recreate it from the policy in this repository.
8. Resume autonomous work. Escalate only at the human-intervention gates defined in `docs/OPERATING_POLICY.md`.

## What survives deletion of a chat

Normally, deleting a chat does not delete this GitHub repository, its issues, commits, task history, Mac-side repository clone, LaunchAgent, or executor installation.

A ChatGPT scheduled task associated with the deleted chat may pause and therefore must be checked/recreated during recovery.

## What must not be stored here

Do not put passwords, OTPs, bank/card numbers, private keys, payment-provider secrets, brokerage credentials, customer secrets, or full identity documents in this repository.

## Current accounting principle

Money earned by this system legally belongs to the account holder/entity operating the accounts, not to the assistant. The assistant may manage business records, allocation recommendations, reinvestment planning, and operating rules. Actual custody, purchases, transfers, withdrawals, and financial account controls remain with the account holder.
