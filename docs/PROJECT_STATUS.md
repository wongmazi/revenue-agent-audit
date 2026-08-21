# Project status

Revenue Agent is an early-stage personal research prototype. This page separates demonstrated behavior from planned work so that readers can evaluate the project without relying on adoption or revenue claims.

## Demonstrated in this repository

- A macOS-oriented, fail-closed task executor with input validation, locking, sandbox-profile generation, artifact limits, and Git-backed state transitions.
- A validated `ACTION_REQUIRED` producer and local notifier with tests for malformed, sensitive, duplicate, and unauthorized events.
- A dependency-free bounty-scoring prototype with fixtures and unit tests.

Production task counts, outcomes, timestamps, and generated artifacts are intentionally omitted from this public copy and cannot be inferred from it.

## Known limitations

- The executor and LaunchAgent contain maintainer-specific absolute paths and are not packaged for general installation.
- The isolation design depends on macOS tooling and has not received an independent security audit.
- Operational task/result data is not included in the audit snapshot.
- There is no CI workflow, compatibility matrix, stable API, or semantic-versioning promise yet.
- This public snapshot has no adoption or contribution claims.

## Near-term release checklist

- [x] Explain project scope, architecture, quick start, security boundaries, and maturity in the README.
- [x] Add contribution guidance and a project-level changelog.
- [x] Prepare honest initial release notes.
- [x] Select and add an MIT open-source license.
- [x] Exclude private/machine-specific historical artifacts from the audit snapshot.
- [x] Add CI for the existing test suites.
- [ ] Replace hard-coded paths with configuration and document installation/uninstallation.
- [x] Publish the audit snapshot without production Git history and run privacy/secret scans.
- [x] Create the private experimental `v0.1.0` release.
- [ ] Replace placeholders and package configuration before any non-audit distribution.
