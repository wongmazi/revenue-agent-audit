# Contributing

Revenue Agent is experimental and security-sensitive. Small, reviewable changes with tests and explicit assumptions are preferred.

## Before opening a change

1. Read `SECURITY.md` and `docs/ARCHITECTURE.md`.
2. Do not commit credentials, tokens, contact details, customer data, full local paths containing private information, or real financial/account data.
3. Use synthetic fixtures for task and artifact examples.
4. Keep the executor fail-closed: invalid or ambiguous inputs should be rejected, not silently accepted.
5. Avoid expanding network, filesystem, account, payment, or public-posting authority.

## Tests

Run the relevant suites from the repository root:

```bash
python3 -m unittest -v action_required.test_producer
python3 -m unittest -v notifier.test_revenue_action_notifier
(cd prototypes/opportunity-scoring && python3 -m unittest -v)
python3 -m unittest -v staging.test_local_maintenance_candidate
```

Document macOS-only behavior that cannot be exercised on another platform. A pull request should explain the safety boundary affected, tests run, and any operational migration required.

## Security reports

Do not open a public issue containing an exploitable vulnerability or sensitive data. Until a dedicated reporting channel is published, contact the maintainer privately through GitHub.
