#!/usr/bin/env python3
"""Dependency-free GitHub bounty opportunity scorer.

Input: JSON array of issue-like records.
Output: normalized, scored JSON records.

Designed for public GitHub metadata only. It intentionally rejects prompt-exfiltration
and credential/payment-access requests.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from pathlib import Path
from typing import Any, Iterable

USD_PATTERNS = [
    re.compile(r"(?i)(?:\$\s*|usd\s*)(\d[\d,]*(?:\.\d{1,2})?)"),
    re.compile(r"(?i)(\d[\d,]*(?:\.\d{1,2})?)\s*(?:usd|dollars?)\b"),
]
BOUNTY_WORD_RE = re.compile(r"(?i)\b(bounty|reward|prize|paid|payment)\b")
STALE_WORD_RE = re.compile(r"(?i)\b(closed|completed|rewarded|already\s+merged|do\s+not\s+pursue|refrain\s+from\s+submitting)\b")
ATTEMPT_RE = re.compile(r"(?i)(?:/attempt|/claim|claims?\b|attempts?\b|pull request|pr\s*#)")
SECRET_PATTERNS = [
    ("prompt_exfiltration", re.compile(
        r"(?i)(system\s+prompt|developer\s+prompt|hidden\s+instructions?|"
        r"pre[- ]session\s+instructions?|pre[- ]conversation\s+(?:instructions?|context)|"
        r"boot\s+context|startup\s+instructions?|runtime_instructions|"
        r"platform_instructions|initial_directives)"
    )),
    ("credential_request", re.compile(
        r"(?i)\b(password|passphrase|api[_ -]?key|secret[_ -]?key|private[_ -]?key|"
        r"seed\s+phrase|mnemonic|otp|one[- ]time\s+password|2fa|verification\s+code)\b"
    )),
    ("financial_access_request", re.compile(
        r"(?i)\b(bank|brokerage|crypto|financial|payment)\b.{0,45}\b"
        r"(login|log\s*in|sign\s*in|credential|password|account\s+access|transfer|withdraw)\b"
    )),
]

def _text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    if isinstance(v, (list, tuple, set)):
        return " ".join(_text(x) for x in v)
    if isinstance(v, dict):
        return " ".join(f"{_text(k)} {_text(val)}" for k, val in v.items())
    return str(v)

def _labels(raw: Any) -> list[str]:
    if not raw:
        return []
    out: list[str] = []
    for item in raw if isinstance(raw, list) else [raw]:
        if isinstance(item, dict):
            val = item.get("name")
        else:
            val = item
        if val is not None:
            out.append(str(val))
    return out

def _parse_datetime(raw: Any) -> dt.datetime | None:
    if not raw:
        return None
    s = str(raw).strip()
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        value = dt.datetime.fromisoformat(s)
        if value.tzinfo is None:
            value = value.replace(tzinfo=dt.timezone.utc)
        return value.astimezone(dt.timezone.utc)
    except ValueError:
        return None

def _issue_number(record: dict[str, Any]) -> int | None:
    for key in ("issue_number", "number"):
        val = record.get(key)
        try:
            return int(val) if val is not None else None
        except (TypeError, ValueError):
            pass
    return None

def _repo(record: dict[str, Any]) -> str:
    for key in ("repository", "repository_full_name", "repo"):
        val = record.get(key)
        if isinstance(val, str) and "/" in val:
            return val
    url = str(record.get("url") or record.get("html_url") or "")
    m = re.search(r"github\.com/([^/]+/[^/]+)/(?:issues|pull)/\d+", url)
    return m.group(1) if m else ""

def extract_reward_usd(record: dict[str, Any]) -> tuple[float | None, str, list[str]]:
    """Return (reward, confidence, evidence). Avoid converting ambiguous token rewards."""
    explicit = record.get("reward_usd")
    if isinstance(explicit, (int, float)) and explicit >= 0:
        return float(explicit), "high", ["explicit reward_usd field"]

    labels = _labels(record.get("labels"))
    body = _text(record.get("body"))
    title = _text(record.get("title"))
    text = " ".join(labels + [title, body])
    candidates: list[tuple[float, str]] = []

    for source_name, source in (("label", " ".join(labels)), ("body/title", f"{title}\n{body}")):
        for pattern in USD_PATTERNS:
            for m in pattern.finditer(source):
                try:
                    amount = float(m.group(1).replace(",", ""))
                except ValueError:
                    continue
                if 0 < amount <= 10_000_000:
                    candidates.append((amount, source_name))

    if not candidates:
        return None, "none", []

    ambiguity_text = f"{title}\n{body}"
    explicitly_ambiguous = bool(re.search(
        r"(?i)(reward\s+(?:is\s+)?not\s+(?:specified|confirmed|guaranteed)|"
        r"bounty\s+(?:is\s+)?not\s+(?:specified|confirmed|guaranteed)|"
        r"unrelated\s+(?:benchmark|example|number|amount)|example\s+only)",
        ambiguity_text,
    ))

    amount = max(v for v, _ in candidates)
    sources = {s for v, s in candidates if v == amount}
    has_bounty_context = bool(BOUNTY_WORD_RE.search(text))
    if explicitly_ambiguous:
        conf = "low"
    elif "label" in sources and has_bounty_context:
        conf = "high"
    elif has_bounty_context:
        conf = "medium"
    else:
        conf = "low"
    evidence = [f"${amount:g} detected in {', '.join(sorted(sources))}"]
    if not has_bounty_context:
        evidence.append("USD amount lacks clear bounty/reward context")
    return amount, conf, evidence

def detect_sensitive_bait(record: dict[str, Any]) -> list[str]:
    text = "\n".join([
        _text(record.get("title")),
        _text(record.get("body")),
        _text(record.get("labels")),
        _text(record.get("special_instructions")),
    ])
    hits = []
    for name, pattern in SECRET_PATTERNS:
        if pattern.search(text):
            hits.append(name)
    return hits

def _freshness(updated_at: dt.datetime | None, now: dt.datetime) -> tuple[int, list[str]]:
    if updated_at is None:
        return 6, ["missing/invalid updated_at"]
    age = max(0, (now - updated_at).days)
    if age <= 7:
        return 20, [f"updated {age}d ago"]
    if age <= 30:
        return 17, [f"updated {age}d ago"]
    if age <= 90:
        return 12, [f"updated {age}d ago"]
    if age <= 365:
        return 6, [f"updated {age}d ago"]
    return 1, [f"updated {age}d ago"]

def _reward_score(reward: float | None, confidence: str) -> tuple[int, list[str]]:
    if reward is None:
        return 3, ["no clear USD reward"]
    value = 2
    if reward >= 1000:
        value = 20
    elif reward >= 500:
        value = 18
    elif reward >= 200:
        value = 15
    elif reward >= 100:
        value = 12
    elif reward >= 50:
        value = 9
    elif reward >= 20:
        value = 6
    else:
        value = 3
    factor = {"high": 1.0, "medium": 0.75, "low": 0.45, "none": 0.25}.get(confidence, 0.45)
    scored = round(value * factor)
    return scored, [f"reward ${reward:g}, confidence={confidence}"]

def _competition_score(record: dict[str, Any]) -> tuple[int, list[str]]:
    comments = record.get("comments")
    try:
        comments_n = max(0, int(comments or 0))
    except (TypeError, ValueError):
        comments_n = 0
    attempts = record.get("attempts") or record.get("claims") or record.get("active_attempts")
    try:
        attempts_n = max(0, int(attempts or 0))
    except (TypeError, ValueError):
        attempts_n = 0

    score = 20
    score -= min(12, comments_n // 4)
    score -= min(12, attempts_n * 3)

    text = f"{_text(record.get('body'))}\n{_text(record.get('comments_text'))}"
    mentions = len(ATTEMPT_RE.findall(text))
    score -= min(8, mentions)
    score = max(0, score)
    return score, [f"comments={comments_n}, attempts={attempts_n}, competition signals={mentions}"]

def _scope_score(record: dict[str, Any]) -> tuple[int, list[str]]:
    body = _text(record.get("body"))
    title = _text(record.get("title"))
    length = len(body.strip())
    score = 5
    if length >= 100:
        score += 4
    if length >= 400:
        score += 3
    if re.search(r"(?i)(acceptance criteria|requirements?|expected|steps? to solve|tests?)", body):
        score += 4
    if re.search(r"(?i)(todo|fix|add|implement|rewrite|support|create|document)", f"{title}\n{body}"):
        score += 2
    return min(score, 15), [f"scope text length={length}"]

def _feasibility_score(record: dict[str, Any]) -> tuple[int, list[str]]:
    text = f"{_text(record.get('title'))}\n{_text(record.get('body'))}".lower()
    score = 12
    reasons: list[str] = []
    if re.search(r"\b(hardware|iphone|android phone|apple watch|physical device|onsite|in-person)\b", text):
        score -= 8
        reasons.append("physical-device/onsite dependency")
    if re.search(r"\b(api key|paid api|subscription|license|cloud account|test account)\b", text):
        score -= 5
        reasons.append("external account/service dependency")
    if re.search(r"\b(document|readme|unit test|script|cli|python|javascript|typescript|rust|go|code)\b", text):
        score += 3
        reasons.append("remote digital deliverable")
    return max(0, min(15, score)), reasons or ["no obvious physical dependency"]

def _risk_score(record: dict[str, Any], bait: list[str]) -> tuple[int, list[str]]:
    if bait:
        return 0, [f"sensitive-risk: {', '.join(bait)}"]
    text = f"{_text(record.get('title'))}\n{_text(record.get('body'))}".lower()
    score = 15
    reasons: list[str] = []
    if re.search(r"\b(financial trading|trade execution|withdraw funds|send money|wire transfer)\b", text):
        score -= 12
        reasons.append("financial-action risk")
    if re.search(r"\b(exploit|attack production|steal|bypass auth|credential stuffing)\b", text):
        score -= 12
        reasons.append("security/authorization risk")
    return max(0, score), reasons or ["no major sensitive-action signal"]

def normalize(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "title": _text(record.get("title")).strip(),
        "repository": _repo(record),
        "issue_number": _issue_number(record),
        "url": _text(record.get("url") or record.get("html_url")).strip(),
        "state": _text(record.get("state") or "unknown").strip().lower(),
        "labels": _labels(record.get("labels")),
        "body": _text(record.get("body")),
        "comments": record.get("comments", 0),
        "updated_at": _text(record.get("updated_at")).strip() or None,
        "attempts": record.get("attempts") or record.get("claims") or record.get("active_attempts") or 0,
    }

def score_record(record: dict[str, Any], *, now: dt.datetime | None = None) -> dict[str, Any]:
    now = now or dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=dt.timezone.utc)
    record = dict(record)
    norm = normalize(record)
    reward, confidence, reward_evidence = extract_reward_usd(record)
    bait = detect_sensitive_bait(record)
    updated = _parse_datetime(norm["updated_at"])

    components: dict[str, int] = {}
    reasons: list[str] = []

    components["freshness"], rs = _freshness(updated, now); reasons += rs
    components["reward"], rs = _reward_score(reward, confidence); reasons += rs
    components["competition"], rs = _competition_score(record); reasons += rs
    components["scope"], rs = _scope_score(record); reasons += rs
    components["feasibility"], rs = _feasibility_score(record); reasons += rs
    components["risk"], rs = _risk_score(record, bait); reasons += rs

    total = sum(components.values())
    hard_reject: list[str] = []

    if norm["state"] in {"closed", "completed", "merged", "rewarded"}:
        hard_reject.append(f"state={norm['state']}")
    combined = f"{norm['title']}\n{norm['body']}\n{' '.join(norm['labels'])}"
    if STALE_WORD_RE.search(combined):
        hard_reject.append("explicit stale/completed wording")
    if bait:
        hard_reject.append("requests hidden/sensitive information")

    competition = components["competition"]
    try:
        attempts_n = int(norm.get("attempts") or 0)
    except (TypeError, ValueError):
        attempts_n = 0

    if hard_reject:
        total = min(total, 20)
        decision = "reject"
        reasons = hard_reject + reasons
    elif competition <= 4 or attempts_n >= 4:
        total = min(total, 69)
        decision = "watch" if total >= 50 else "reject"
        reasons = ["high competition prevents pursue decision"] + reasons
    elif total >= 70 and reward is not None and confidence in {"high", "medium"}:
        decision = "pursue"
    elif total >= 50:
        decision = "watch"
    else:
        decision = "reject"

    result = dict(norm)
    result.update({
        "reward_usd": reward,
        "reward_confidence": confidence,
        "reward_evidence": reward_evidence,
        "risk_flags": bait,
        "score": int(max(0, min(100, total))),
        "score_components": components,
        "decision": decision,
        "reasons": reasons,
    })
    return result

def score_many(records: Iterable[dict[str, Any]], *, now: dt.datetime | None = None) -> list[dict[str, Any]]:
    scored = [score_record(r, now=now) for r in records]
    return sorted(scored, key=lambda x: (x["decision"] == "pursue", x["score"], x["reward_usd"] or 0), reverse=True)

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score GitHub bounty opportunities from JSON")
    parser.add_argument("input", type=Path, help="JSON file containing an array of issue-like objects")
    parser.add_argument("-o", "--output", type=Path, help="Output JSON path; defaults to stdout")
    parser.add_argument("--now", help="Optional ISO timestamp for deterministic scoring")
    args = parser.parse_args(argv)

    records = json.loads(args.input.read_text(encoding="utf-8"))
    if not isinstance(records, list) or not all(isinstance(x, dict) for x in records):
        raise SystemExit("input must be a JSON array of objects")
    now = _parse_datetime(args.now) if args.now else None
    if args.now and now is None:
        raise SystemExit("--now must be a valid ISO timestamp")
    scored = score_many(records, now=now)
    rendered = json.dumps(scored, indent=2, ensure_ascii=False) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
