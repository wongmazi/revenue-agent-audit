# Initial release notes (draft)

## Revenue Agent v0.1.0 — experimental foundation

Revenue Agent is a macOS-oriented research prototype for executing narrowly scoped AI-agent tasks with GitHub-backed coordination and an auditable, fail-closed local runner.

### Included

- Versioned task and result records.
- Disposable workspaces, explicit read-only path grants, and artifact controls.
- Pre-run rejection of selected high-risk actions.
- A validated human-action queue and local notification gate.
- Synthetic feasibility examples and a dependency-free bounty-scoring prototype.

### Important limitations

This release is not a hosted service, production security product, or autonomous-income claim. It has no claimed external users or revenue, has not received an independent security audit, and currently requires maintainer-specific macOS configuration.

### Before making the repository public

- Review current files and Git history for secrets, personal data, and unnecessary machine-specific artifacts.
- Confirm the CI workflow passes on GitHub.
- Replace hard-coded installation paths with configuration.
- Make the repository public only after that review.
