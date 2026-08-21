# Security policy

The executor is intentionally narrow:

- Only tasks with `task.json` status exactly equal to `ready` are processed.
- Task IDs and task files are validated; symlinked task inputs are rejected.
- Each run gets a new directory under `runtime/workdirs/`.
- Codex uses approval mode `never`, ephemeral sessions, ignored user
  configuration/rules, and disabled browser, app, plugin, computer-control,
  image-generation, shell-snapshot, and multi-agent features.
- A macOS sandbox profile permits task file reads only from system/runtime
  locations, this private repository, and exact read-only paths explicitly
  listed by the task. Writes are limited to the task's fresh workspace.
- macOS does not support nesting Codex's Seatbelt profile inside the executor's
  stricter Seatbelt profile. Codex therefore reports `danger-full-access`, but
  it remains inside the externally enforced profile. Only the signed Codex
  binary can access `~/.codex` and the network; model-generated child commands
  cannot access either.
- External paths can only be authorized read-only. The home directory root,
  filesystem root, and other broad paths are rejected.
- Prompts requesting payments, financial-account access, public posting, or
  other listed high-risk external actions are rejected before Codex runs.
- Generated artifacts must be regular files, cannot be symlinks, and are
  capped by count and total size before being copied into Git results.
- Tasks can declare required artifact paths and SHA-256 hashes; a missing or
  mismatched artifact makes the run fail even if Codex exits successfully.

The executor never disables SIP, Gatekeeper, the application firewall, or any
other macOS security feature.
