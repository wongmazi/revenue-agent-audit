# Opportunity scoring prototype

Dependency-free Python prototype for scoring public GitHub bounty opportunities.

## Run

```bash
python3 bounty_radar.py fixtures.json --now 2026-08-17T12:00:00Z
python3 bounty_radar.py fixtures.json -o sample_output.json --now 2026-08-17T12:00:00Z
```

## Test

```bash
python3 -m unittest -v
```

## Input

A JSON array of issue-like objects. Useful fields include:

- `repository` / `repository_full_name`
- `issue_number` / `number`
- `url`
- `title`
- `state`
- `labels`
- `body`
- `comments`
- `attempts` / `claims`
- `updated_at`
- optional explicit `reward_usd`

## Output

Each item includes normalized metadata plus:

- `reward_usd`
- `reward_confidence`
- `risk_flags`
- `score`
- `score_components`
- `decision`: `pursue`, `watch`, or `reject`
- evidence/reasons

This prototype is a screening tool, not proof that a bounty will pay. Verify payout and platform rules from authoritative sources before committing work.
