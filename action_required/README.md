# ACTION_REQUIRED queue

This directory defines the only Revenue Agent event that may reach the trusted local iMessage notifier.

Queue files belong under `action_required/queue/` and must be UTF-8 JSON matching `ACTION_REQUIRED.schema.json`. The local notifier rejects symlinks, oversized files, unknown fields, privacy/credential fields, non-`ACTION_REQUIRED` events, and actions that do not explicitly require the account holder.

Production event writers must use `action_required/producer.py` as the canonical output gate. The producer requires `action_kind` before writing, reads its accepted values from `ACTION_REQUIRED.schema.json`, rejects test events, validates the complete output, writes atomically, and refuses to overwrite an existing queue file. A direct JSON commit that has not passed this producer validation is not a valid Revenue Agent event.

Allowed action kinds are limited to:

- login, registration, or identity verification;
- sending a formal bid or customer message;
- accepting a contract;
- confirming a quote or commercial commitment;
- receiving or withdrawing funds; and
- another action that genuinely can be performed only by the account holder.

Normal scans, no-opportunity results, generated samples, Codex tests, health checks, and routine completion events must never be queued here.

The production checkout is always `main`, tracking `origin/main`. Before each scan, the local notifier requires a clean, operation-free checkout and permits only an `origin/main` to `main` fast-forward. Dirty, ahead, diverged, conflicted, merge, rebase, cherry-pick, revert, or bisect states fail closed before any queue entry is processed. No reset, clean, rebase, or force operation is used.

Any queue filename, event ID, opportunity/issue ID, project, channel, or action kind containing `test` (case-insensitive) is treated as a test marker. Such an event must declare `"test": true` and use `"action_kind": "test"`. The production LaunchAgent has no general test-send flag and therefore rejects every new test unless an exact one-shot binding exists.

For an automatic end-to-end test, the account holder may pre-arm a single local authorization with `--arm-one-shot-test-send --authorize-event /Users/AUDIT_USER/revenue-agent-audit/action_required/queue/<file>.json`. The private version-2 authorization file remains outside GitHub, expires after 24 hours, and binds one valid `test: true` event by event ID, exact queue-file SHA-256, and action hash. Version-1 or malformed authorizations fail closed. Invalid, changed, or unrelated tests cannot consume the binding, and ordinary ACTION_REQUIRED events are unaffected. The production LaunchAgent never carries an arm flag.

The one-shot authorization is atomically consumed before the sender is called, so it permits at most one attempt, not one success. State distinguishes authorization consumption, an attempt in progress, a terminal failure, and a successful handoff. Sender failures record only the event reference, safe error class, and raw `imsg` exit code; message text and recipient data are never logged. Failed action hashes are terminal and are not retried automatically. `--probe-imsg` performs only a non-sending executable and version check; it does not claim that phone delivery works.

Do not place recipients, Apple IDs, phone numbers, email addresses, tokens, credentials, OTPs, Messages data, or other secrets in queue files. Recipient resolution and notification state stay only in the existing local `CodexIMessageWatcher` support directory.

The production LaunchAgent runs in live `send` mode only after an explicit account-holder transition. It still requires `--confirm-send-action-required`, applies the same validation and local dedup state, and uses only the fixed `/opt/homebrew/bin/imsg` transport. It contains no alternate sender or fallback transport. Dry-run observations and successful sends remain separate buckets.
