# Revenue Agent Architecture

## Durable components

### GitHub control-plane repository
`example-owner/revenue-agent-audit` is the durable coordination and audit layer.

It stores:
- opportunity records in GitHub issues;
- queued work under `tasks/`;
- executor outputs under `results/`;
- executor source and security policy;
- durable business policy under `docs/`.

### Mac mini executor
The Mac mini is the local execution node. A user-level LaunchAgent polls the repository approximately every 60 seconds. It accepts only tasks whose status is exactly `ready`, works in an isolated task directory, runs Codex non-interactively under the repository's sandbox policy, and writes status/results back to GitHub.

### ChatGPT / assistant
ChatGPT is the research, orchestration, evaluation, and human-escalation layer. It should use GitHub as persistent state rather than depending on a single chat thread.

### Scheduled opportunity radar
A ChatGPT scheduled/conditional task performs periodic public opportunity discovery and qualification. Scheduled tasks may be tied to the chat that created them; if that chat is deleted, the task may need to be recreated. The durable recovery instructions and business policy remain in this repository.

## Core loop

1. Discover public paid opportunities.
2. Verify freshness, legitimacy, platform rules, competition, and payment credibility.
3. Estimate cost, time, expected net profit, and delivery risk.
4. Reject weak opportunities and continue scanning.
5. Record qualified candidates as GitHub issues.
6. Where safe, queue a synthetic/public-data validation task for the Mac executor.
7. Read Mac/Codex results and refine the opportunity record.
8. Continue autonomously until a human-intervention gate is reached.
9. Prepare proposal, quote, delivery plan, and minimal user action.
10. After a real order, produce, test, review, and prepare delivery.
11. Record actual received revenue and direct costs separately from candidate budgets.
12. Feed lessons back into discovery and scoring.

## Concurrency rule

Do not remotely rewrite or cancel a task file that may already be in the process of being claimed by the Mac executor unless the current executor synchronization logic explicitly handles that race safely. Prefer append-only opportunity records or GitHub issue updates for control-plane changes.

Concurrent remote task-state updates and local task claims are a known hazard. The synchronization design should fail closed when histories diverge or a Git operation is active, so a conflict cannot silently corrupt task state.

## Availability limitations

The Mac execution layer depends on the machine being powered, awake enough to run the user LaunchAgent, network-connected, and logged into the relevant macOS user session after reboot. GitHub and ChatGPT-side research can continue when the Mac executor is temporarily unavailable.
