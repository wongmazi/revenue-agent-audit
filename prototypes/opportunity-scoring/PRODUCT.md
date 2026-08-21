# Opportunity scoring prototype — declarative product note

## Target users
- Open-source contributors who want paid tasks instead of browsing issue trackers manually.
- Independent developers optimizing for reward/time.
- AI coding agents that need a safety and economic filter before attempting public bounty work.

## Value proposition
GitHub search results and third-party bounty indexes can be stale. A raw “bounty” label also does not answer whether an issue is still open, crowded, well-scoped, payable, or safe for an autonomous agent. The prototype converts public issue metadata into a deterministic pursue/watch/reject decision with evidence.

## Scoring fields
The prototype scores:
- freshness
- reward clarity/value
- competition
- scope clarity
- remote delivery feasibility
- sensitive-action risk

It separately extracts an estimated USD reward and confidence rather than pretending every dollar figure is a verified reward.

## Safety differentiation
The scorer hard-rejects records that request hidden model instructions, startup context, credentials, passwords, OTP/2FA, or financial-account access. This is useful for agentic bounty markets where malicious contributor-traceability requirements can be disguised as acceptance criteria.

## Deployment options
1. CLI/library for a hypothetical agent pipeline.
2. GitHub App that scores saved searches or issues.
3. Hosted API/MCP tool.
4. Marketplace package such as an Apify-style pay-per-event tool.

## Zero-upfront launch path
1. Use the dependency-free CLI internally.
2. Feed it candidates already found by public search.
3. Measure whether it reduces time wasted on stale/crowded/unsafe tasks.
4. If useful, publish a free public version or marketplace listing using a free account.
5. Add monetization only after users/runs appear; do not pay for ads, API credits, servers, or premium plans in advance.

## Monetization hypotheses
- Low-price pay-per-event charge per scored issue/search batch.
- Paid export/API for ranked opportunities.
- Free CLI + paid hosted automation.
- Use internally even if external monetization fails: higher hit rate on paid bounty work can itself justify the tool.

## Main risks
- GitHub/marketplace metadata can be incomplete or stale.
- Reward detection from text is heuristic; payment must be verified from authoritative platform data before work.
- A crowded bounty can change quickly after scoring.
- GitHub API rate limits may require optional user-authenticated tokens for high-volume deployment.
- Marketplace discovery is not guaranteed.

## Next cheapest validation experiment
Run this scorer on a review-approved set of synthetic or public candidates collected by a separate discovery process. Compare its decisions against manual verification:
- stale false positives caught
- high-competition tasks avoided
- hidden-instruction bait rejected
- number of genuinely pursuable opportunities surfaced
- time saved per candidate

Do not spend money. Only consider publishing/monetizing after this internal test produces useful separation.
