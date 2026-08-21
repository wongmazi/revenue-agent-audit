# Revenue Agent

Revenue Agent is an experimental, security-focused framework for running narrowly scoped AI-agent tasks on a local Mac while using GitHub as a durable control plane and audit trail.

The project explores a practical question: how can an agent discover and validate remote-work opportunities without giving untrusted task prompts broad access to the host machine, accounts, or data? It is a personal, early-stage project—not a hosted service, a claim of autonomous income, or a production-ready security boundary.

## What is here

- A fail-closed Python executor that accepts versioned task files and runs Codex in disposable workspaces.
- A task/result protocol that records state transitions and generated artifacts in Git.
- A local notification gate for the small set of actions that require the account holder.
- A dependency-free GitHub bounty-scoring prototype.

## Architecture

```text
ChatGPT / operator
        |
        v
GitHub repository (tasks, policy, audit history)
        |
        v
Mac LaunchAgent -> trusted local runner -> sandboxed Codex workspace
        |                                      |
        +---------- status and artifacts <-----+
        |
        +-> validated ACTION_REQUIRED event -> local notifier -> human
```

The repository is the durable coordination layer. The checked-in runner is copied to an untracked trusted location before use, so a remote commit cannot directly replace the code executed by `launchd`. See [Architecture](docs/ARCHITECTURE.md) for the full flow.

## Quick start (development only)

Requirements: macOS, Python 3, Git, and the Codex CLI. The production paths and LaunchAgent files are currently specific to the maintainer's machine; review and adapt them before local use.

```bash
python3 -m unittest -v action_required.test_producer
python3 -m unittest -v notifier.test_revenue_action_notifier
(cd prototypes/opportunity-scoring && python3 -m unittest -v)
```

To inspect the task contract, start with [this example](#task-format). Do not point the executor at sensitive data or install the LaunchAgent until you have reviewed `executor/runner.py`, [SECURITY.md](SECURITY.md), and the operating policy.

## Task format

Each task lives under `tasks/<task-id>/` with a `task.json` and `PROMPT.md`. The executor accepts only the exact status `ready`.

```json
{
  "id": "example-task",
  "status": "ready",
  "created_at": "2026-08-17T00:00:00Z",
  "description": "A short description",
  "authorized_read_paths": [],
  "required_artifacts": [
    {"path": "output.txt", "sha256": "<64 lowercase hex characters>"}
  ],
  "max_runtime_seconds": 300
}
```

External read paths are optional, must be exact absolute paths, and are read-only. Results are recorded under `results/<task-id>/<run-id>/`; task status progresses to `running` and then `succeeded`, `failed`, or `policy_rejected`.

## Security design

The runner is designed to reduce impact when task content is malicious or mistaken:

- strict task IDs, schemas, sizes, runtime limits, and symlink rejection;
- fresh workspaces with explicit, read-only external path grants;
- an outer macOS sandbox and a restricted Codex invocation;
- pre-run rejection of listed high-risk actions;
- capped and optionally hash-verified output artifacts;
- a separate, validated human-action notification channel;
- no payment, credential, public-posting, or financial-account authority.

These are defense-in-depth controls, not a formal security proof. macOS-specific assumptions and current limitations are documented in [SECURITY.md](SECURITY.md).

## Current status

This repository is an active personal research prototype. The local task loop and notification validation have automated tests. Operational task/result evidence is excluded from this sanitized copy. It has no claimed external users, revenue, uptime guarantee, security audit, or stable public API. Placeholder paths, packaging, and scheduler configuration still need work before a general-purpose release.

See [Project status](docs/PROJECT_STATUS.md) for verified capabilities and known gaps.

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Security policy](SECURITY.md)
- [Operating policy](docs/OPERATING_POLICY.md)
- [Project status](docs/PROJECT_STATUS.md)
- [Recovery guide](docs/RECOVERY.md)
- [Contributing](CONTRIBUTING.md)
- [Changelog](CHANGELOG.md)
- [Initial release draft](docs/RELEASE_NOTES.md)

## Contributing

Issues and focused pull requests are welcome once the repository is public. Please read [CONTRIBUTING.md](CONTRIBUTING.md), especially the rules against committing credentials, personal data, customer data, or machine-specific secrets.

## License

This project is available under the [MIT License](LICENSE).
